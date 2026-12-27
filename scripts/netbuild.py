"""Shared code for turning OpenStreetMap lines into a Move It import file for Cities: Skylines (2015).

Move It's "Restore" places every node and segment at the coordinates saved in the file. The file
layout follows Move It's own export code (Selection, NodeState and SegmentState in
github.com/Quboid/CS-MoveIt). Game coordinates: x is east and z is north, in metres from the
map centre, and y is height. Heightmap row 0 is the north edge of the map.
"""
import heapq, math, os
from collections import defaultdict
from xml.sax.saxutils import escape
import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage as nd
import realstruct
import pointkey

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME_HALF = 8640.0
EDGE = 8600.0          # keep nodes this far inside the map edge
N = 1081
M_PER_DEG = 111320.0
SEG_LEN = 80.0         # longest segment, game metres
MAX_TURN = 30.0        # a segment's curve turns at most this many degrees, so bends and
                       # roundabouts get more, shorter segments and stay round
MIN_CURVE_SEG = 10.0   # but a segment on a bend is at least this long
TIGHT_SEG = 7.0        # ... or this, on a street tightbend.py has been over ("eased"), whose nodes go
                       # at the ends of each bend (bends_fair):
STREET_TIE = float(os.environ.get("NET_STREET_TIE", "4.0"))   # weight of the tie between two eased streets
                       # side by side (side_ties): the lower one's levelled band would take the ground
                       # from under the higher one (check_net's wall)
STREET_TIE_MOST = float(os.environ.get("NET_STREET_TIE_MOST", "4.5"))  # ... while their own land is no further
                       # apart in height than this (wall_ties' WALL_MOST), fading out over the next
STREET_TIE_FADE = 2.5  # this much: a street on land 10 m above the one beside it is on a real bank. Tied,
                       # the View Road cul-de-sac at (1025, -6528) on the 1.5x map sat 4.7 m under its land
EATEN_KNOT = 40.0      # on eased streets, two junctions up to this far apart become one where the piece
EATEN_CHAIN = 45.0     # between them (a way up to this long) is eaten by their cuts (under corners.SPAN left),
EATEN_DY = 4.0         # if their heights are within this
CORNER_GRADE = 0.38    # an eased street's piece climbs at most this between the corners its junctions leave it
                       # (check_net's limit is 50%; at 0.45 a dozen pieces still came out at 51 to 59%,
                       # their nodes moved a little after the heights were settled)
CORNER_SPAN = 2.0      # ... taken as at least this far apart
SEG_OVER = 0.6 * MIN_CURVE_SEG   # how far over SEG_LEN bends() lets a way's last piece run
BEND_NEAR = 4.0        # corners of a line closer together than this are one bend
BEND_MIN = 12.0        # a bend turning less than this, in degrees, gets no nodes of its own
BEND_TURN = 36.0       # a piece on a bend turns at most this
BEND_PAD = 2.0         # a bend's first and last nodes go this far outside it,
BEND_RADIUS = 10.0     # or far enough that a single corner is turned on this radius
STREET_GRADE = 0.15    # pieces allowed to climb more steeply than this are city streets
MIN_CROSS_ANGLE = 20.0 # degrees; lines meeting at less than this are side by side, not crossing
LAYER_CROSS_ANGLE = 8.0  # ... unless they are on different OpenStreetMap layers, down to this
SEA = 40.0             # sea level; nothing on the ground sits lower than SEA + SEA_CLEAR
SEA_CLEAR = 1.5
FOLLOW_GRADE = 0.10    # pieces allowed to climb this steeply or more follow the ground closely:
FOLLOW_DEV = 2.0       # a node goes in wherever the ground bulges more than this from a straight
                       # line between two nodes, and the ground under the centre is the target
FOLLOW_WEIGHT = 4.0
# Motorway carriageways and ramps running side by side are tied to one height (side_ties): the
# game levels the land beside each ground piece to that piece, and the lowest level wins, so a
# ramp a few metres above its motorway floats over the motorway's bench.
TIE_REACH = 6.0        # two such lines with their edges this close are tied at full weight ...
TIE_FADE = 8.0         # ... fading to nothing over this much more (the game's two bands meet)
TIE_ANGLE = 20.0       # they must run within this many degrees of each other
TIE_KIND_GRADE = 0.05  # only kinds held to a grade over this and up to FOLLOW_GRADE: motorways and ramps
TIE_WEIGHT = float(os.environ.get("NET_TIE_WEIGHT", "4.0"))  # the tie's weight in settle(), as FOLLOW_WEIGHT
REAL_WEIGHT = float(os.environ.get("NET_REAL_WEIGHT", "2.0"))  # weight of a motorway node's real surface as its target
TRACK_REAL_WEIGHT = float(os.environ.get("NET_TRACK_REAL_WEIGHT", "8.0"))  # the same for track,
                       # held harder: the real track keeps within the line's grade, and at
                       # REAL_WEIGHT the smoothing still sank the Johnsonville line 2 m under it
REAL_DIG = 3.0        # ...but it aims no further than this under the ground at the node
REAL_FILL = 3.5        # ...nor further than this over it (under HANGING)
EMBANKED = 5.0         # a motorway piece really on the ground stays the ground piece up to this far above it
TIE_REAL = 2.0         # where both real surfaces are known the tie keeps their difference, at
TIE_REAL_FADE = 2.0    # full weight up to TIE_REAL apart and fading to nothing over this more
SNAP = 3.0             # chain ends closer than this become one node
JUNCTION_MERGE = 18.0  # street junctions closer than this become one
# One city intersection drawn as several junctions (slip lanes, ramp ends on a street, a little
# one-way loop at a bridge end) is a knot of slivers and overlapping pavement in the game. Two
# city junctions joined by a street or ramp, directly or through plain nodes, become one when
# they are closer than KNOT in plan and KNOT_DY in height and the way between them is shorter
# than KNOT_CHAIN, together with any other junction joined to them the same way; the node kept
# is the one on the more important road. Only if the junction they make is one the game can
# draw by the corner rule (review/game_rules/junctions.md): at most KNOT_DEG roads, no moved
# road leaving it within KNOT_ANGLE degrees of another (merges at 12 to 25 degrees, never
# flatter), and each moved piece longer than the cut the corner rule gives it there, plus
# KNOT_PIECE where its far end is a junction too; and no moved piece swinging more than
# KNOT_SWING about its far end, which would bend the road. Two roads from the knot to the same
# junction side by side become one road. See knot() and ring_knot() in build.
KNOT = 25.0
KNOT_CHAIN = 35.0
KNOT_DY = 5.0             # (TRIANGLE_DY where any of the junctions is on the ground)
KNOT_DEG = 6
KNOT_ANGLE = 12.0
KNOT_PIECE = 12.0
KNOT_SWING = 22.0         # degrees a moved piece may swing about its far end
KNOT_DOUBLE = 120.0       # two roads from a knot to the same junction within this distance ...
KNOT_DOUBLE_ANGLE = 30.0  # ... and closer than this in angle are one road ...
KNOT_KINK = 20.0          # ... unless that leaves a bend sharper than this in the road at its far end
RING_JOIN = 10.0          # two roads meeting a roundabout closer than this along it meet it at one node
MIN_SEG = 6.0          # segments shorter than this are merged away; near a junction the corner
                       # rule sets the shortest piece instead (corners.junction_needs)
JUNCTION_REACH = 80.0  # how far along each line leaving a junction the corner rule looks
JUNCTION_SLACK = 4.0   # the first node beyond a junction goes this far past the game's cut there
JUNCTION_TURN = 45.0   # ... unless the piece from the junction would then turn more than this, in degrees
JUNCTION_TURN_RAIL = 15.0  # (for track, whose curves are gentler and whose bends show sooner)
JUNCTION_MOVE = 30.0   # and only for cuts up to this long; longer ones are shallow merges
TRIANGLE = 12.0        # a street segment shorter than this closing a thin triangle is merged away ...
TRIANGLE_OTHER = 10.0  # ... and any other kind shorter than this
DOUBLE_LEN = 45.0      # two lines of street this short between the same two junctions are one street
DOUBLE_FAR = float(os.environ.get("NET_DOUBLE_FAR", "110"))  # ... and so are two up to this long that are nowhere
                       # their two half widths apart: they lie in each other all the way (the lanes of an airport
                       # forecourt drawn as three one-way streets 54 m long, 5 m apart)
# kinds that carry traffic one way only; where a merge leaves a one-way and a two-way piece
# between the same two nodes, the two-way one is kept so no movement is lost
ONE_WAY = {"Oneway Road", "Large Oneway", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road",
           "HighwayRamp", "Highway", "Two Lane Highway", "Four Lane Highway",
           # the UK motorway pack's slip road, as a carriageway on its own or a ramp (ukmotorway.py)
           "UK Carriageway 1", "UK Carriageway 2", "UK Carriageway 3",
           "UK Slip Road 1", "UK Slip Road 2", "UK Slip Road 3"}
# the two-way street of the same width, for two one-way streets merged into one piece
TWO_WAY_OF = {"Oneway Road": "Basic Road", "Small 3 Lane 1 Way Road": "Small 4 Lane Road",
              "Small 4 Lane 1 Way Road": "Small 4 Lane Road", "Large Oneway": "Large Road"}
TRIANGLE_DY = 1.5      # ... when its two ends are meant to be within this height of each other
TRIANGLE_ANGLE = 30.0  # degrees; among city streets of different kinds or directions, the
                       # triangle counts as thin when its corner opposite the short side is under this
CLEARANCE = 8.0        # height of a bridge deck above a road or track it crosses
BRIDGE_GRADE = 0.06    # steepest climb towards that clearance
ELEVATED_ABOVE = 2.5   # a bridge node this far above the ground uses the elevated piece
SPAN_OVER = 4.0        # a one-piece bridge with the land this far under it ...
SPAN_POINTS = 4        # ... at this many of its 15 inner points is a deck (less is a low bank, as it was)
HANGING = 4.0          # a ground piece with an end this far above the ground uses the elevated piece
REAL_DECK = 30.0       # a bridge run stands at least at its real deck (structure.json's bridge
                       # class, given to each way as "real" by realstruct.annotate) where that deck
                       # is between ELEVATED_ABOVE and this far over the heightmap's ground: the
                       # Thorndon motorway viaduct was built on the ground 8 m under its real deck
DECK_END = 40.0        # but no higher than BRIDGE_GRADE allows from a run's end at a junction this
                       # close to it
UNDER_BELOW = 8.0      # a tunnel node this far below the ground uses the tunnel piece (the game's
                       # own tool uses 8 m); portals planned by portals.py set their own
TUNNEL_COVER = 8.0     # a tunnel stays at least this far below the ground where it can
TUNNEL_DIP = 8.0       # a tunnel drops this much below the line between its portals
TUNNEL_GRADE = 0.10    # how fast it drops from each portal
UNDER_DIG = 2.0        # a ground line held under another file's bridge may sit this far below
                       # the ground there; any deeper and it goes over as before
# Ground pieces side by side at different heights: the game levels a band beside each and keeps
# the lower level where two bands meet, so the higher road floats over a cut
LEVEL_BAND = 5.66 + 1.0  # the band beside a ground piece on a city's fine ground, and a margin
LEVEL_ELEVATE = float(os.environ.get("NET_LEVEL_ELEVATE", "2.5"))  # a ground piece floating this
                       # much over a band beside it is made elevated (0 turns this off), if ...
LEVEL_POINTS = 3       # ... it does so at this many of its 15 inner points (a fifth of it) ...
LEVEL_CLEAR = 1.5      # ... the deck is this far above the land and that band ...
LEVEL_LOW = 3          # ... at all but this many inner points ...
LEVEL_ON_LAND = -0.5   # ... and nowhere further than this under its land ...
LEVEL_STUB = 20.0      # ... and it is this long, unless it joins another elevated piece
LEVEL_STUB_RAIL = 32.0  # ... or, for track, this long (two 12 m corner cuts and 8 m between)
# A street on a wall: the same, where the higher piece is a street that stays on the ground. Its
# slab hides a drop of about 2 m at its edge; over that the sky shows under it (wall_ties)
WALL_TIE = float(os.environ.get("NET_WALL_TIE", "24"))   # the tie's weight in settle() for each point (0 turns it off)
WALL_GAP = 5.66 + 2.0  # edges closer than this: the band and half a cell of the 4 m ground (the check's)
WALL_FROM = float(os.environ.get("NET_WALL_FROM", "1.2"))  # tied where they would settle over this apart in height ...
WALL_MOST = float(os.environ.get("NET_WALL_MOST", "4.5"))  # ... and no more than this: a higher wall is real, and stays
WALL_KEEP = float(os.environ.get("NET_WALL_KEEP", "0.5"))  # the height the tie aims to leave between them (1.6 and
                       # 1.0 for these two left a third more walls at 2.0 to 2.3 m, where the sky still showed)
WALL_MOVE = float(os.environ.get("NET_WALL_MOVE", "1.75"))  # a tied node moves no further than this
WALL_OFF = float(os.environ.get("NET_WALL_OFF", "2.5"))  # ... and no further than this from its own land (check_net's
                       # scar is 4 m, and at HANGING a ground piece becomes an elevated one)
WALL_NODE = 12.0       # not within this, plus the half width, of a junction the two share or are one piece from
WALL_DECK = float(os.environ.get("NET_WALL_DECK", "2.3"))  # a street on a bridge's way left on the ground this far
                       # above a ground piece beside it, edges under WALL_GAP apart, is built as a deck (0: off) ...
WALL_DECK_LEN = 8.0    # ... if it is so for this far along it
WALL_DECK_MOTORWAY = os.environ.get("NET_WALL_DECK_MOTORWAY", "1") != "0"  # ... and so is a motorway (not a ramp)
                       # (any version): SH1's split-level carriageways, 3.2 m apart in height at their
                       # real 16 to 18 m centres, left the upper one's edge over the sky (10 December 2026)
LANDING_MARGIN = 4.0   # a bridge landing in a lower band is elevated this far past the band
LANDING_SHARE = 0.6    # ... if that is no more than this share of the ground piece
NODE_TYPE, SEGMENT_TYPE = 0x05000000, 0x06000000   # InstanceID type codes for net nodes and segments
# Where the real structure knows a bridge's deck over a line on the ground, the bridge takes the
# real clearance instead of CLEARANCE, but never less than the game needs. The game's own test
# (ItemClass.CheckCollisionType, used by NetTool and NetSegment.OverlapQuad, each quad at its own
# height) says an elevated piece and a ground or elevated piece under it collide unless the
# deck's bottom, its road plus m_minHeight, is above the lower piece's road plus its m_maxHeight.
# The netinfo dump gives m_maxHeight 5 for every ground and elevated road and track piece the
# build uses, and m_minHeight -2 for the narrow elevated pieces below and -3 for the rest (the
# highways, the ramp, Medium, Large and Large Oneway). So the game needs more than 7 m under a
# narrow deck and more than 8 m under a highway, so a highway deck takes game_clearance (8.6 m)
# where that is more than CLEARANCE.
GAME_TOP = 5.0
DECK_DEPTH = {"Basic Road": 2.0, "Oneway Road": 2.0, "Small 4 Lane Road": 2.0,
              "Small 3 Lane 1 Way Road": 2.0, "Small 4 Lane 1 Way Road": 2.0, "Train Track": 2.0}
DECK_DEPTH_OTHER = 3.0
GAME_CLEAR_MARGIN = 0.6  # over the game's limit; the 3D check lets a crossing fall 0.5 m short
REAL_CLEAR_CLASSES = ("grade", "embankment", "cutting")  # the line under, as the real structure has it
REAL_CLEAR_REACH = 3.0   # the real deck's class must hold this far either side of the crossing
# A city bridge taking a real clearance comes down towards a junction at its end, on the ground,
# at up to this grade. Under BRIDGE_GRADE the extra metres the game needs over the real clearance
# lift the junction: at Aotea Quay the real deck rises 2.8 m in 42 m (6.7%) from the junction
# under SH1 to 5.1 m over the SH1 on-ramp; 7.6 m there at 6% left the junction 3 m up on
# elevated pieces. The real deck there climbs 6.4 to 8% (45.8 m at the junction, 47.9 m 26 m on,
# 48.6 m at the crossing); 9% (the motorways' own limit) brings the junction to 46.5 m. The game
# lets these pieces climb 25% (m_maxSlope), but its slope test from corner to corner allows 50%
# on the short piece a junction leaves, and 12% took the piece off the Aotea junction to 51%.
# Not towards a raised roundabout's ring: at Melling its short pieces came out too steep.
CITY_BRIDGE_GRADE = 0.09


def game_clearance(kind, kinds):
    """The least height between a deck of this kind's elevated piece and a road or track under
    it that the game's collision test accepts, with GAME_CLEAR_MARGIN."""
    depth = DECK_DEPTH.get(kinds.get(kind, {}).get("ground", kind), DECK_DEPTH_OTHER)
    return GAME_TOP + depth + GAME_CLEAR_MARGIN


def crossing_clearance(top, s_top, low, s_low, kinds):
    """The clearance for way top crossing over way low, at arcs s_top and s_low along them:
    the real clearance where the real structure has top on a bridge there and low on the
    ground, kept between the game's need (game_clearance) and CLEARANCE; elsewhere CLEARANCE,
    or the game's need where that is more (a motorway deck: CLEARANCE is the game's limit
    itself, and the 3D check's half-metre allowance left the Thorndon viaduct 7.5 m over the
    railway at (-3134, 230), in the collision range).
    Returns (clearance, True if it came from the real structure)."""
    need = game_clearance(top["kind"], kinds) if top is not None else CLEARANCE
    plain = max(CLEARANCE, need)
    if (top is None or low is None or "real" not in top or "real" not in low
            or low.get("role") or low["tunnel"] or top["tunnel"]):
        return (CLEARANCE if top is None or top["tunnel"] else plain), False
    Lt, Ll = polyline_len(top["pts"])[-1], polyline_len(low["pts"])[-1]
    if (realstruct.class_between(top, s_top - REAL_CLEAR_REACH, s_top + REAL_CLEAR_REACH, Lt) != "bridge"
            or realstruct.class_between(low, s_low - REAL_CLEAR_REACH, s_low + REAL_CLEAR_REACH, Ll)
            not in REAL_CLEAR_CLASSES):
        return plain, False
    real = realstruct.surface_at(top, s_top, Lt) - realstruct.surface_at(low, s_low, Ll)
    if not math.isfinite(real) or real >= CLEARANCE or need >= CLEARANCE:
        return plain, False
    return max(need, real), True


def polyline_len(pts):
    return np.concatenate([[0], np.cumsum(np.hypot(*np.diff(np.array(pts, float), axis=0).T))])


def straight_pieces(lines):
    """Every straight piece of a list of polylines in (x, z), as two arrays of start and end points."""
    lines = [np.asarray(o, float) for o in lines if len(o) >= 2]
    if not lines:
        return np.zeros((0, 2)), np.zeros((0, 2))
    return np.concatenate([o[:-1] for o in lines]), np.concatenate([o[1:] for o in lines])


def seg_hits(p0, p1, q0, q1):
    """Where straight pieces p0-p1 cross q0-q1 in plan, for arrays of (x, z) points that broadcast
    together. Returns t (fraction along p), u (fraction along q) and a mask of the pairs that are
    not parallel and where u lies in [0, 1]; the caller decides how to treat t at the ends."""
    p0x, p0z, p1x, p1z = p0[..., 0], p0[..., 1], p1[..., 0], p1[..., 1]
    q0x, q0z, q1x, q1z = q0[..., 0], q0[..., 1], q1[..., 0], q1[..., 1]
    d = (p1x - p0x) * (q1z - q0z) - (p1z - p0z) * (q1x - q0x)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = ((q0x - p0x) * (q1z - q0z) - (q0z - p0z) * (q1x - q0x)) / d
        u = ((q0x - p0x) * (p1z - p0z) - (q0z - p0z) * (p1x - p0x)) / d
    ok = (np.abs(d) >= 1e-9) & (u >= 0.0) & (u <= 1.0)
    return t, u, ok


# The true-scale map's centre. Places written down in game metres (structure.json, the
# boulevard's area in pairs.py) are in this map's coordinates; Frame.from_true moves them onto
# another map, such as the 1.5x one. Heights are the same on both maps (real + 42 m).
TRUE_LAT, TRUE_LON = -41.27, 174.82


class Frame:
    """Converts between latitude/longitude, game coordinates and heightmap heights."""
    def __init__(self, heightmap, lat, lon, scale):
        self.lat, self.lon, self.scale = lat, lon, scale
        self.k = math.cos(math.radians(lat))
        self.g = np.asarray(Image.open(os.path.join(ROOT, heightmap))).astype(float) / 65535 * 1024
        self.cell = 2 * GAME_HALF / (N - 1)
        self.heightmap = heightmap

    def xz(self, p):
        return ((p["lon"] - self.lon) * M_PER_DEG * self.k * self.scale,
                (p["lat"] - self.lat) * M_PER_DEG * self.scale)

    def is_true_scale(self):
        return (self.lat, self.lon, self.scale) == (TRUE_LAT, TRUE_LON, 1.0)

    def from_true(self, x, z):
        """Game coordinates on the true-scale map (scalars or arrays) moved onto this map. On the
        true-scale map itself they come back unchanged."""
        if self.is_true_scale():
            return x, z
        k0 = math.cos(math.radians(TRUE_LAT))
        lon = TRUE_LON + np.asarray(x, float) / (M_PER_DEG * k0)
        lat = TRUE_LAT + np.asarray(z, float) / M_PER_DEG
        return ((lon - self.lon) * M_PER_DEG * self.k * self.scale,
                (lat - self.lat) * M_PER_DEG * self.scale)

    def to_true(self, x, z):
        """The inverse of from_true: game coordinates on this map (scalars or arrays) moved onto
        the true-scale map. On the true-scale map itself they come back unchanged."""
        if self.is_true_scale():
            return x, z
        k0 = math.cos(math.radians(TRUE_LAT))
        lon = self.lon + np.asarray(x, float) / (M_PER_DEG * self.k * self.scale)
        lat = self.lat + np.asarray(z, float) / (M_PER_DEG * self.scale)
        return ((lon - TRUE_LON) * M_PER_DEG * k0, (lat - TRUE_LAT) * M_PER_DEG)

    def ground(self, x, z):
        r = (GAME_HALF - np.asarray(z, float)) / self.cell
        c = (np.asarray(x, float) + GAME_HALF) / self.cell
        return nd.map_coordinates(self.g, [np.atleast_1d(r), np.atleast_1d(c)], order=1, mode="nearest")

    CLIP_MIN = 1.0      # metres: a cut closer than this to the last point inside adds no point

    @staticmethod
    def _crossing(a, b):
        """The fractions (t0, t1) of the segment a to b that lie inside the square of half side
        EDGE (Liang and Barsky's clipping), or None when none of it does."""
        t0, t1 = 0.0, 1.0
        for p, q in ((-(b[0] - a[0]), a[0] + EDGE), (b[0] - a[0], EDGE - a[0]),
                     (-(b[1] - a[1]), a[1] + EDGE), (b[1] - a[1], EDGE - a[1])):
            if p == 0:
                if q < 0:
                    return None
            elif p < 0:
                t0 = max(t0, q / p)
            else:
                t1 = min(t1, q / p)
        return (t0, t1) if t0 <= t1 else None

    def clip(self, pts):
        """Split a line where it leaves the map, that is where it passes EDGE (motorways and the
        rest stop that far short of the true edge, and the user drags them out to it). A segment
        that crosses EDGE is cut there, so the line runs right up to it rather than stopping at
        its last point inside. Returns (points, starts at map edge, ends at map edge)."""
        inside = lambda p: abs(p[0]) <= EDGE and abs(p[1]) <= EDGE
        at = lambda a, b, t: (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        far = lambda a, b: math.hypot(b[0] - a[0], b[1] - a[1]) >= self.CLIP_MIN
        runs, run, cut_before = [], [], False
        for i, p in enumerate(pts):
            if inside(p):
                if not run and i > 0:            # coming back onto the map: start at the cut
                    cut = self._crossing(pts[i - 1], p)
                    if cut is not None and far(at(pts[i - 1], p, cut[0]), p):
                        run.append(at(pts[i - 1], p, cut[0]))
                run.append(p)
                continue
            if run:                              # leaving the map: end at the cut
                cut = self._crossing(run[-1], p)
                if cut is not None and far(run[-1], at(run[-1], p, cut[1])):
                    run.append(at(run[-1], p, cut[1]))
                if len(run) >= 2:
                    runs.append((run, cut_before, True))
                run = []
            elif i > 0:                          # both ends off the map, but it may cut a corner
                cut = self._crossing(pts[i - 1], p)
                if cut is not None and far(at(pts[i - 1], p, cut[0]), at(pts[i - 1], p, cut[1])):
                    runs.append(([at(pts[i - 1], p, cut[0]), at(pts[i - 1], p, cut[1])], True, True))
            cut_before = True
        if len(run) >= 2:
            runs.append((run, cut_before, False))
        return runs


class Line3D(list):
    """One built segment as (x, y, z) points along its curve, as build returns them. upper is
    True when OpenStreetMap (or separate.fix_crossings) puts the line above the ground: a bridge
    or layer 1 or more. The other file's build uses it to keep its ground lines under it."""
    upper = False


# game_profile: the game's heights along a piece. Off by default: tried on 11 December 2026 and not
# yet through the gate (review/fixes_11dec/heightcurve.md); NET_GAME_HEIGHT=1 turns it on
GAME_HEIGHT = os.environ.get("NET_GAME_HEIGHT", "0") != "0"
# each line build returns also carries the game's own curve (line.game), plan and height, which
# wallpush.find then judges the walls on, as the checker does; nothing else reads it. Off by default:
# tried on 11 December 2026, it cleared 17 walls but its new moves left overlaps and pinched kerbs
# (review/fixes_11dec/heightcurve.md); NET_GAME_LINES=1 turns it on
GAME_LINES = os.environ.get("NET_GAME_LINES", "0") != "0"


class _Profile:
    def __init__(self, gp, a, b):
        self.gp, self.a, self.b = gp, a, b

    def heights(self, y, n):
        """(pieces, n) heights at n = 9 or 17 points evenly spaced in the quadratic's parameter."""
        y = np.asarray(y, float)
        if self.gp is not None:
            return self.gp.heights(y, n)
        t = np.linspace(0, 1, n)
        f = t if n == 9 else 3 * t ** 2 - 2 * t ** 3     # what the build read before 11 December
        return y[self.a][:, None] + (y[self.b] - y[self.a])[:, None] * f[None, :]

    def points(self, y, n):
        """(pieces, n, 3) points along the game's own curve (plan and height), or None for the
        old reading."""
        return None if self.gp is None else self.gp.points(y, n)


def game_profile(nodes, segments, kinds, on=None):
    """The height the game draws along each segment, at the points the build samples its plan
    curve at (the quadratic through the control point at 9 or 17 even steps of its parameter),
    for any node heights: profile.heights(y, 9 or 17).

    The game takes only the two end directions from a Move It file and sets their rise itself
    (check_net.GameProfile, as check_net reads a finished file): level out of every node that
    isn't a Middle node, so a steep short piece between junctions climbs on an S, up to 3.4 m
    off the straight line in its middle; at a Middle node on the piece's own grade, held level
    at a crest or dip. Before 11 December the build read heights straight from node to node
    (crossings, the lines it returns, which wallpush's trials check) or on 3t^2 - 2t^3 of the
    quadratic's parameter (the bands, wall ties), and the checker, now on the game's curve, found
    walls, overlaps and floating pieces just over its limits that the build had planned just
    under them. A segment's prefab is the one it has, or until the pieces are chosen the one its
    role gives (slope, tunnel) or the ground one; node types follow corners.node_type.
    NET_GAME_HEIGHT=0 gives the old readings (on: True or False to ask regardless)."""
    a = np.array([sg["a"] for sg in segments], int); b = np.array([sg["b"] for sg in segments], int)
    if not (GAME_HEIGHT if on is None else on) or not len(segments):
        return _Profile(None, a, b)
    import check_net as cn
    A = np.array([[nodes[sg["a"]]["x"], nodes[sg["a"]]["z"]] for sg in segments], float)
    B = np.array([[nodes[sg["b"]]["x"], nodes[sg["b"]]["z"]] for sg in segments], float)
    C = np.array([sg["ctrl"] for sg in segments], float).reshape(-1, 2)
    tq = np.linspace(0, 1, 65)[None, :, None]
    Q = (1 - tq) ** 2 * A[:, None] + 2 * (1 - tq) * tq * C[:, None] + tq ** 2 * B[:, None]
    cum = np.concatenate([np.zeros((len(A), 1)), np.cumsum(np.hypot(*np.diff(Q, axis=1).transpose(2, 0, 1)), 1)], 1)
    share = cum / np.maximum(cum[:, -1:], 1e-9)

    def prefab(sg):
        k_ = kinds[sg["kind"]]
        if sg.get("prefab"):
            return sg["prefab"]
        return k_["slope"] if sg.get("role") == "slope" else (k_["tunnel"] if sg.get("role") == "tunnel" else k_["ground"])
    gp = cn.GameProfile(A, B, C, a, b, [prefab(sg) for sg in segments], [sg.get("invert", True) for sg in segments],
                        {9: share[:, ::8], 17: share[:, ::4]})
    return _Profile(gp, a, b)


CORNER_LATE_MOVE = 3.0   # ease_corners_late moves a node no further than this


def ease_corners_late(nodes, segments, kinds, priority):
    """Ease the streets that still climb too steeply between their corners, once every piece
    has its final prefab and place.

    The corner limit in the height settling (CORNER_GRADE over what the junctions leave of a
    piece) is worked out before the pieces are chosen, as if every piece were the ground one.
    But the game makes a node where a street meets its own elevated piece a junction (two
    different prefabs: corners.node_type), and cuts both pieces back there as at a crossroads,
    so a short piece beside a street's bridge kept its whole climb over 2 to 4 m of road: Putnam
    Link Road beside its viaduct, 2.2 m in 2.1 m (check_net's toosteep, 105%, 1.75x residential
    map), and the approaches to the Hobson Street and Boulcott Street bridges. Here the cuts
    are worked out again with the prefabs and node types the file will hold, by
    checks_extra.corner_spans (toosteep's own terrain_sim copy of the game's corner rule), and any street piece climbing more than CORNER_GRADE of what
    is left is eased the way settle() eases: the excess is shared between its two ends, or
    taken wholly by one where the other is held, and the pieces beyond follow within their own
    limits (the kind's grade over their length, and CORNER_GRADE over their span for streets).
    A node is held where it is a portal's, underground, elevated, held for a crossing's
    clearance, or on a line that isn't a street (a ground node where a street meets its own
    bridge moves, as the Hobson Street approach must); none moves more than
    CORNER_LATE_MOVE. Returns the number of nodes moved."""
    import checks_extra
    live = [j for j, sg in enumerate(segments) if sg is not None]
    # the network as check_net reads it from the file, so the spans are toosteep's own
    use, nd_ = [], {}
    for j in live:
        sg = segments[j]
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        C = np.asarray(sg["ctrl"], float)
        a, b = np.array([A["x"], A["z"]]), np.array([B["x"], B["z"]])
        c1, c2 = a + 2 / 3 * (C - a), b + 2 / 3 * (C - b)
        ya, yb = A["y"], B["y"]
        use.append({"id": j, "a": sg["a"], "b": sg["b"], "prefab": sg.get("prefab") or kinds[sg["kind"]]["ground"],
                    "bez": [[a[0], ya, a[1]], [c1[0], ya + (yb - ya) / 3, c1[1]],
                            [c2[0], ya + 2 * (yb - ya) / 3, c2[1]], [b[0], yb, b[1]]]})
    for i, n_ in enumerate(nodes):
        segs_ = [segments[k] for k in n_.get("segs", []) if segments[k] is not None]
        if not segs_:
            continue
        ks = n_.get("kinds") or [sg["kind"] for sg in segs_]
        kind = next((k2 for k2 in priority if k2 in ks), segs_[0]["kind"])
        k_ = kinds[kind]
        prefab = k_["tunnel"] if n_.get("underground") else (k_["elevated"] if n_.get("elevated") else k_["ground"])
        flags = "Underground" if n_.get("underground") else ("" if n_.get("elevated") else "OnGround")
        nd_[i] = {"pos": [n_["x"], n_["y"], n_["z"]], "prefab": prefab, "flags": flags}
    spans = checks_extra.corner_spans(use, nd_)
    # a roundabout's pieces of a street's kind count as street, as in settle()'s corner limit:
    # a ground junction on a ring may move to ease the ring piece beside it
    street = lambda sg: kinds[sg["kind"]]["grade"] > STREET_GRADE and not sg.get("role")
    allow = {}
    for j in live:
        sg = segments[j]
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        L = math.hypot(B["x"] - A["x"], B["z"] - A["z"])
        lim = kinds[sg["kind"]]["grade"] * L if not sg.get("role") else math.inf
        span = spans.get(j)
        if street(sg) and span is not None:
            lim = min(lim, CORNER_GRADE * max(min(span, L), CORNER_SPAN))
        allow[j] = lim
    # only street nodes on the ground move: every piece at the node a street. A street's own
    # bridge piece may meet it there (the node stays a ground node, OnGround in the file)
    # A roundabout's node may move though it stands elevated: a ring that climbs round to a deck
    # has its junctions a few metres up on the way (Johnsonville, true scale primary), and a ring
    # node isn't held for a crossing unless it is marked so
    free = {}
    for i, n_ in enumerate(nodes):
        segs_ = [segments[k] for k in n_.get("segs", []) if segments[k] is not None]
        ring_ = any(sg.get("rbt") for sg in segs_)
        free[i] = bool(segs_) and not (n_.get("pin") or n_.get("hold") or n_.get("underground")
                                       or (n_.get("elevated") and not ring_) or n_.get("tunnel")) and all(street(sg) for sg in segs_)
    y0 = {i: n_["y"] for i, n_ in enumerate(nodes)}
    todo = [j for j in live if abs(nodes[segments[j]["a"]]["y"] - nodes[segments[j]["b"]]["y"]) > allow[j] + 1e-3
            and street(segments[j])]
    if not todo:
        return 0
    first = list(todo)
    for _ in range(400):
        if not todo:
            break
        later = set()
        for j in todo:
            sg = segments[j]
            A, B = sg["a"], sg["b"]
            dy = nodes[A]["y"] - nodes[B]["y"]
            over = abs(dy) - allow[j]
            if over <= 1e-3:
                continue
            ra = free[A] and abs(nodes[A]["y"] - y0[A]) < CORNER_LATE_MOVE
            rb = free[B] and abs(nodes[B]["y"] - y0[B]) < CORNER_LATE_MOVE
            if not (ra or rb):
                continue
            fa = 0.5 if ra and rb else (1.0 if ra else 0.0)
            sign = 1.0 if dy > 0 else -1.0
            for n_, share, sgn in ((A, fa, -sign), (B, 1 - fa, sign)):
                if share <= 0:
                    continue
                want = nodes[n_]["y"] + sgn * over * share
                nodes[n_]["y"] = float(np.clip(want, y0[n_] - CORNER_LATE_MOVE, y0[n_] + CORNER_LATE_MOVE))
                later |= set(k for k in nodes[n_]["segs"] if segments[k] is not None)
        todo = sorted(later)
    moved = [i for i in y0 if abs(nodes[i]["y"] - y0[i]) > 1e-3]
    still = sum(1 for j in first if abs(nodes[segments[j]["a"]]["y"] - nodes[segments[j]["b"]]["y"]) > allow[j] + 0.05)
    print(f"  streets too steep between their corners once the pieces are chosen: {len(first)}; "
          f"{len(moved)} node(s) moved up to {max([abs(nodes[i]['y'] - y0[i]) for i in moved] or [0]):.1f} m, "
          f"{still} still too steep")
    return len(moved)


_r2 = pointkey.r2           # round(v, 2), fast (see pointkey.py)
point_key = pointkey.key    # a point's node key: its plan position to the centimetre


def build(frame, ways, kinds, priority, out, title, also_cross=(), others3d=(), write=True):
    """ways: dicts with kind, pts (game x, z), bridge, tunnel, clip_start, clip_end.
    kinds: kind -> dict(ground, elevated, tunnel, slope, grade, colour).
    priority: kinds in the order used to choose a node's piece where kinds meet.
    also_cross: lines from other files that bridges in this one must clear.
    others3d: those lines' segments as (x, y, z) points, once built, for the check in 3D.
    write: False leaves out the file and the picture, for a pass whose file a later pass writes.
    Returns this file's segments as (x, y, z) points along each curve."""
    ground = frame.ground
    key = point_key

    # junctions: way ends, and any point used by more than one way
    def count_uses():
        u = defaultdict(int)
        for w in ways:
            for p in set(key(p) for p in w["pts"]):
                u[p] += 1
        return u
    uses = count_uses()

    # consecutive bridge pieces form one bridge, and consecutive tunnel pieces one tunnel, when
    # exactly two pieces of the same type meet and nothing else joins there
    def groups(flag):
        idx = [i for i, w in enumerate(ways) if w[flag]]
        ends = defaultdict(list)
        for i in idx:
            ends[key(ways[i]["pts"][0])].append((i, 0)); ends[key(ways[i]["pts"][-1])].append((i, 1))
        joinable = lambda p: len(ends[p]) == 2 and uses[p] == 2
        seen, out_ = set(), []
        for i in idx:
            if i in seen:
                continue
            # walk back to the start of the run, then forward
            cur, rev = i, False
            for _ in range(len(idx)):
                start = key(ways[cur]["pts"][-1] if rev else ways[cur]["pts"][0])
                if not joinable(start):
                    break
                other = [e for e in ends[start] if e[0] != cur]
                if not other or other[0][0] == i:
                    break
                cur, rev = other[0][0], other[0][1] == 0
            run = []
            for _ in range(len(idx) + 1):
                if cur in seen:
                    break
                seen.add(cur); run.append((cur, rev))
                end = key(ways[cur]["pts"][0] if rev else ways[cur]["pts"][-1])
                if not joinable(end):
                    break
                other = [e for e in ends[end] if e[0] != cur]
                if not other:
                    break
                cur, rev = other[0][0], other[0][1] == 1
            out_.append(run)
        return out_

    def crossings(pts, others, which=False):
        """Arc positions where pts crosses any of the other lines, with the ground height there.
        others is the (Q0, Q1) pair of arrays from straight_pieces. which adds the index of the
        other line's straight piece and the fraction along it."""
        P = np.array(pts, float); s = polyline_len(pts)
        Q0, Q1 = others
        # only pieces of the other lines that come near this line's bounding box can cross it
        lo, hi = P.min(axis=0) - 1, P.max(axis=0) + 1
        near = ((np.maximum(Q0, Q1) >= lo) & (np.minimum(Q0, Q1) <= hi)).all(axis=1)
        q0, q1 = Q0[near][None, :, :], Q1[near][None, :, :]
        p0, p1 = P[:-1][:, None, :], P[1:][:, None, :]
        t, u, ok = seg_hits(p0, p1, q0, q1)
        i, j = np.nonzero(ok & (t > 0.0) & (t < 1.0))
        if not len(i):
            return []
        tt = t[i, j]
        X = P[i] + tt[:, None] * (P[i + 1] - P[i])
        out_ = list(zip((s[i] + tt * (s[i + 1] - s[i])).tolist(), ground(X[:, 0], X[:, 1]).tolist()))
        if which:
            out_ = [o + (int(q), float(f)) for o, q, f in zip(out_, np.nonzero(near)[0][j], u[i, j])]
        return out_

    # Each tunnel's portals, by the recipe measured in the game (portals.py): one slope piece per
    # portal from the open end on the land to the mouth 12 m under it, deep end first, and the
    # tunnel between the mouths deep enough that the game leaves the land alone. The tunnel's
    # ways and the approach roads as far as each slope's open end become new ways with their
    # heights planned; nothing moves sideways.
    import portals
    import check_net as cn
    ways = list(ways)
    hw_of = lambda k_: cn.HALF_WIDTH.get(cn.base_name(kinds[k_]["ground"]), 8.0)
    portals.plan(ways, key, groups("tunnel"), ground, kinds, hw_of, also_cross, frame=frame)
    ways = [w for w in ways if w is not None]
    uses = count_uses()

    # planned height along each bridge or tunnel, as a function of (way index, distance along way)
    plan = {}
    plain = straight_pieces([w["pts"] for w in ways if not w["bridge"] and not w["tunnel"]] + list(also_cross))
    # the way each of plain's straight pieces belongs to and the arc along it where the piece
    # starts, in straight_pieces' order; another file's line is its way when that file's build
    # (others3d) carries it, else None
    other_way = {id(o.way["pts"]): o.way for o in others3d if getattr(o, "way", None) is not None}
    plain_own, plain_arc = [], []
    for w, o in ([(w, w["pts"]) for w in ways if not w["bridge"] and not w["tunnel"]]
                 + [(other_way.get(id(o)), o) for o in also_cross]):
        if len(o) >= 2:
            plain_own += [w] * (len(o) - 1); plain_arc += polyline_len(o)[:-1].tolist()
    decks = straight_pieces([w["pts"] for w in ways if w["bridge"]])

    def real_deck(spans, P, s):
        """(arcs, heights) along a bridge run of its real deck, where structure.json has one
        between ELEVATED_ABOVE and REAL_DECK over the heightmap's ground, or None. A deck lower
        than that is left to the ground and the clearances, so it never lifts a line onto
        elevated pieces just to stand a metre or two higher. Not on a run that another bridge
        crosses in plan: two real decks side by side that the build's lines cross (separate.py
        moves them) can't both stand at their real heights (the Thorndon ramps came within 4 m
        of each other once both were raised)."""
        da, dh = [], []
        for wi, rev, s0, wl in spans:
            dk = realstruct.deck_along(ways[wi], wl)
            if dk is not None:
                da.append(s0 + (wl - dk[0] if rev else dk[0])); dh.append(dk[1])
        if not da or crossings([tuple(q) for q in P], decks):
            return None
        da, dh = np.concatenate(da), np.concatenate(dh)
        g = ground(np.interp(da, s, P[:, 0]), np.interp(da, s, P[:, 1]))
        ok = (dh <= g + REAL_DECK) & (dh >= g + ELEVATED_ABOVE)
        return (da[ok], dh[ok]) if ok.any() else None
    grounded = {key(p) for w in ways if not w["bridge"] and not w["tunnel"] for p in (w["pts"][0], w["pts"][-1])}
    def cleared_crossings(pts, spans, ends):
        """crossings(pts, plain) for a bridge run, each as (arc, ground, clearance, grade
        towards the run's start, grade towards its end): the clearance from
        crossing_clearance, and CITY_BRIDGE_GRADE towards a junction at an end of a city
        bridge whose clearance came from the real structure (BRIDGE_GRADE otherwise)."""
        out_ = []
        # a junction at grade: one where a line on the ground meets the bridge (not a raised
        # roundabout's ring, whose short pieces between junctions can't take the steeper grade)
        at_grade = [uses[e] > 2 and e in grounded for e in ends]
        for sc, yc, q, f in crossings(pts, plain, which=True):
            clr, from_real, g0, g1 = CLEARANCE, False, BRIDGE_GRADE, BRIDGE_GRADE
            low = plain_own[q]
            span = next((sp for sp in spans if sp[2] - 1e-6 <= sc <= sp[2] + sp[3] + 1e-6), None)
            if low is not None and span is not None:
                wi, rev, s0, wl = span
                s_top = wl - (sc - s0) if rev else sc - s0
                s_low = plain_arc[q] + f * float(np.hypot(*(plain[1][q] - plain[0][q])))
                clr, from_real = crossing_clearance(ways[wi], s_top, low, s_low, kinds)
                if from_real and kinds[ways[wi]["kind"]]["grade"] > STREET_GRADE:
                    g0 = CITY_BRIDGE_GRADE if at_grade[0] else BRIDGE_GRADE
                    g1 = CITY_BRIDGE_GRADE if at_grade[1] else BRIDGE_GRADE
            out_.append((sc, yc, clr, g0, g1))
        return out_
    bruns = []                     # bridge runs, planned below once they all are known
    for flag in ("bridge", "tunnel"):
        for run in groups(flag):
            pts, spans = [], []
            for wi, rev in run:
                wp = ways[wi]["pts"][::-1] if rev else ways[wi]["pts"]
                s0 = polyline_len(pts)[-1] if pts else 0.0
                pts.extend(wp if not pts else wp[1:])
                spans.append((wi, rev, s0, polyline_len(wp)[-1]))
            s = polyline_len(pts); L = s[-1]
            first, last = run[0], run[-1]
            def end_height(p, clipped):
                return float(ground(*p)[0]) - (15.0 if (clipped and flag == "tunnel") else 0.0)
            c0 = ways[first[0]]["clip_end" if first[1] else "clip_start"]
            c1 = ways[last[0]]["clip_start" if last[1] else "clip_end"]
            y0, y1 = end_height(pts[0], c0), end_height(pts[-1], c1)
            if flag == "bridge":
                ends = (key(pts[0]), key(pts[-1]))
                bruns.append({"spans": spans, "L": L, "y0": y0, "y1": y1, "cr": cleared_crossings(pts, spans, ends),
                              "ends": ends, "meet": {}, "P": np.array(pts), "s": s,
                              "deck": real_deck(spans, np.array(pts), s)})
                continue
            P = np.array(pts)
            def prof(sv, y0=y0, y1=y1, L=L, P=P, s=s, c0=c0, c1=c1):
                x, z = np.interp(sv, s, P[:, 0]), np.interp(sv, s, P[:, 1])
                # distance to the nearest real portal; an end cut off by the map edge has none
                d = min(sv if not c0 else math.inf, L - sv if not c1 else math.inf)
                line = y0 + (y1 - y0) * sv / L - min(TUNNEL_DIP, TUNNEL_GRADE * d)
                return min(line, float(ground(x, z)[0]) - min(TUNNEL_COVER, TUNNEL_GRADE * d))
            for wi, rev, s0, wl in spans:
                plan[wi] = (lambda sv, s0=s0, wl=wl, rev=rev, prof=prof: prof(s0 + (wl - sv if rev else sv)))
    # the heights portals.py planned for its slopes, tunnels and cuttings
    for wi, w in enumerate(ways):
        if w.get("tplan"):
            plan[wi] = w["tplan"]

    # A bridge climbs to CLEARANCE over each line it crosses and comes down at BRIDGE_GRADE
    # (or to the real clearance, and at CITY_BRIDGE_GRADE, as cleared_crossings says).
    # A raised roundabout (roundabout.py raises one that is mostly on bridges) and the bridges
    # leading onto it share the height where they meet: a bridge's end next to a higher one
    # starts at that height and comes down from it the same way, so the whole ring stands clear
    # of the road under it and the roads leading off come down from it. Each pass carries
    # heights one bridge further; they only rise. Elsewhere bridges meeting at a junction keep
    # their own heights: sharing them there lifted the tangle of ramps at Aotea Quay.
    def bprof(b, sv):
        y = b["y0"] + (b["y1"] - b["y0"]) * sv / b["L"]
        if b["deck"] is not None:
            # at least the real deck, coming down from it no faster than BRIDGE_GRADE; within
            # DECK_END of a run's end at a junction, climbing from the end no faster either (a
            # deck lifted right up to a junction made a too-steep street piece at the Dowse
            # interchange, since the junction's corners leave the piece short)
            yd = float(np.max(b["deck"][1] - BRIDGE_GRADE * np.abs(b["deck"][0] - sv)))
            if sv < DECK_END and uses[b["ends"][0]] > 2:
                yd = min(yd, b["y0"] + BRIDGE_GRADE * sv)
            if b["L"] - sv < DECK_END and uses[b["ends"][1]] > 2:
                yd = min(yd, b["y1"] + BRIDGE_GRADE * (b["L"] - sv))
            y = max(y, yd)
        for sc, yc, clr, g0, g1 in b["cr"]:
            y = max(y, yc + clr - (g0 if sv < sc else g1) * abs(sv - sc))
        for sc, ye in b["meet"].items():
            y = max(y, ye - BRIDGE_GRADE * abs(sv - sc))
        return y
    on_ground = {key(p) for w in ways if not w["bridge"] for p in w["pts"]}
    on_ring = {key(p) for w in ways if w.get("rbt") and w["bridge"] for p in w["pts"]}
    at_end = defaultdict(list)
    for bi, b in enumerate(bruns):
        for k, sv in ((b["ends"][0], 0.0), (b["ends"][1], b["L"])):
            if k in on_ring and k not in on_ground:
                at_end[k].append((bi, sv))
    for _ in range(20):
        lift = []
        for bi, b in enumerate(bruns):
            for sv, k in ((0.0, b["ends"][0]), (b["L"], b["ends"][1])):
                h = max((bprof(bruns[bj], sj) for bj, sj in at_end[k] if bj != bi), default=-math.inf)
                if h > bprof(b, sv) + 0.05:
                    lift.append((bi, sv, h))
        if not lift:
            break
        for bi, sv, h in lift:
            bruns[bi]["meet"][sv] = max(bruns[bi]["meet"].get(sv, -math.inf), h)
    # A bridge never runs below the ground. A street that crosses over a short tunnel is made a
    # bridge for BRIDGE_REACH either side (separate.fix_crossings), and its straight line between
    # two ends lower down the hill went 9 m into the hill above the Karori Tunnel.
    def above_ground(b, sv):
        x, z = np.interp(sv, b["s"], b["P"][:, 0]), np.interp(sv, b["s"], b["P"][:, 1])
        return max(bprof(b, sv), float(ground(x, z)[0]))
    for b in bruns:
        prof = lambda sv, b=b: above_ground(b, sv)
        for wi, rev, s0, wl in b["spans"]:
            plan[wi] = (lambda sv, s0=s0, wl=wl, rev=rev, prof=prof: prof(s0 + (wl - sv if rev else sv)))

    # split ways into chains between junctions, and place nodes along each: at most SEG_LEN
    # apart, and closer on bends so that no segment turns more than MAX_TURN degrees
    def place(P, s_, L, follow=False, least=MIN_CURVE_SEG):
        """Arc positions of the nodes along polyline P of length L."""
        if L <= least:
            return np.array([0.0, L])
        m = bends(P, s_, L, least) if least == MIN_CURVE_SEG else bends_fair(P, s_, L, least)
        if not follow:
            return m
        # add nodes where the ground bulges away from a straight line between two nodes, so a
        # road that follows the ground has no cutting or bank between its nodes
        for _ in range(6):
            out_, grew = [m[0]], False
            for a, b in zip(m[:-1], m[1:]):
                if b - a >= 2 * MIN_CURVE_SEG:
                    sv = np.linspace(a, b, 9)
                    g = ground(np.interp(sv, s_, P[:, 0]), np.interp(sv, s_, P[:, 1]))   # all nine at once
                    dev = np.abs(g - (g[0] + (g[-1] - g[0]) * (sv - a) / (b - a)))
                    if dev.max() > FOLLOW_DEV:
                        out_.append(float(sv[int(np.argmax(dev[1:-1])) + 1])); grew = True
                out_.append(b)
            m = np.array(out_)
            if not grew:
                break
        return m

    def bends_fair(P, s_, L, least):
        """Arc positions of the nodes along a street whose bends are to be drawn cleanly. The
        game draws each piece as a curve between its two end directions, with handles that
        reach at most to where those directions cross: a piece with its corner near one end is
        drawn with nearly all its turn in the first metre or two, and the kerb on the inside
        pinches there (a 25 m piece turning 44 degrees 3 m from its start pinched as hard as a
        hairpin, 1.2x residential map, 7 December 2026). So each bend (corners closer than
        BEND_NEAR together, turning BEND_MIN or more one way) gets a node just before it and
        one just after, and enough between that no piece turns more than BEND_TURN; the pieces
        between bends are straight, and no longer than SEG_LEN (or a little over, as bends()
        leaves a last piece: SEG_OVER)."""
        V = np.diff(P, axis=0)
        ang = np.arctan2(V[:, 1], V[:, 0])
        turn = np.degrees((np.diff(ang) + math.pi) % (2 * math.pi) - math.pi)     # at P[1:-1]
        at = s_[1:-1]
        # the bends: runs of corners turning the same way, close together
        runs = []
        for k in np.nonzero(np.abs(turn) >= 0.5)[0]:
            if runs and at[k] - runs[-1][1] <= BEND_NEAR and turn[k] * runs[-1][2] > 0:
                runs[-1][1] = at[k]; runs[-1][2] += turn[k]; runs[-1][3].append(k)
            else:
                runs.append([at[k], at[k], turn[k], [k]])
        runs = [r for r in runs if abs(r[2]) >= BEND_MIN]
        if not runs:
            n = max(1, int(math.ceil((L - SEG_OVER) / SEG_LEN)))
            return np.linspace(0.0, L, n + 1)
        marks = [0.0]
        for i, (s0, s1, th, ks) in enumerate(runs):
            th = abs(th)
            pad = max(BEND_PAD, (least - (s1 - s0)) / 2, BEND_RADIUS * math.tan(math.radians(min(th, 120.0)) / 2) - (s1 - s0) / 2)
            before = s0 - (runs[i - 1][1] if i else 0.0)
            after = (runs[i + 1][0] if i + 1 < len(runs) else L) - s1
            lo = s0 - min(pad, before / 2 if i else before)
            hi = s1 + min(pad, after / 2 if i + 1 < len(runs) else after)
            # a node closer than this to the line's end is the end itself
            if lo < 0.6 * least:
                lo = 0.0
            if L - hi < 0.6 * least:
                hi = L
            n = max(1, min(int(math.ceil(th / BEND_TURN)), int((hi - lo) / least)))
            inner = []
            if n > 1:
                # nodes where the bend has turned each n-th of its whole
                cum = np.cumsum(np.abs(turn[ks]))
                for j in range(1, n):
                    k = int(np.searchsorted(cum, cum[-1] * j / n))
                    k0 = max(k - 1, 0)
                    f = 0.5 if k == 0 else (cum[-1] * j / n - cum[k0]) / max(cum[k] - cum[k0], 1e-9)
                    x = at[ks[k]] if k == 0 else at[ks[k0]] + f * (at[ks[k]] - at[ks[k0]])
                    inner.append(float(min(max(x, lo + j * 0.01), hi)))
                if len(ks) == 1 or (s1 - s0) < 0.5 * (hi - lo):
                    # a corner at a point, or nearly: evenly along the piece instead
                    inner = [lo + (hi - lo) * j / n for j in range(1, n)]
            marks += [lo] + inner + [hi]
        marks.append(L)
        marks = sorted(set(round(float(m), 4) for m in marks))
        # nodes too close together become one, midway (never the line's ends)
        out = [marks[0]]
        for m in marks[1:]:
            if m - out[-1] < MIN_SEG + 0.5 and len(out) > 1 and m < L - 1e-3:
                out[-1] = (out[-1] + m) / 2
            elif m - out[-1] < MIN_SEG + 0.5 and len(out) > 1 and m >= L - 1e-3:
                # a bend at the line's very end keeps the node before it, moved back to leave
                # the shortest piece, where there is room
                back = L - (MIN_SEG + 0.5)
                if back - out[-2] >= MIN_SEG + 0.5:
                    out[-1] = back
                    out.append(L)
                else:
                    out[-1] = L
            elif m - out[-1] < 1e-6:
                continue
            else:
                out.append(m)
        if L - out[-1] > 1e-3:
            out.append(L)
        else:
            out[-1] = L
        # long straights in pieces of SEG_LEN at most
        fin = [out[0]]
        for m in out[1:]:
            n = max(1, int(math.ceil((m - fin[-1] - SEG_OVER) / SEG_LEN)))
            a = fin[-1]
            fin += [a + (m - a) * j / n for j in range(1, n + 1)]
        return np.array(fin)

    def bends(P, s_, L, least=MIN_CURVE_SEG):
        n = max(2, int(L / 2.0))
        sv = np.linspace(0, L, n + 1)
        Q = np.stack([np.interp(sv, s_, P[:, 0]), np.interp(sv, s_, P[:, 1])], 1)
        head = np.unwrap(np.arctan2(np.diff(Q[:, 1]), np.diff(Q[:, 0])))
        turn = np.concatenate([[0], np.cumsum(np.abs(np.diff(head)))]) * 180 / math.pi  # at each step
        marks, last, lt = [0.0], 0.0, 0.0
        for k in range(1, len(head)):
            here = sv[k]
            if (here - last >= SEG_LEN or (turn[k] - lt >= MAX_TURN and here - last >= least))                     and L - here >= least * 0.6:
                marks.append(here); last, lt = here, turn[k]
        marks.append(L)
        # even out the spacing between bend-driven marks a little so lengths don't jump
        m = np.array(marks)
        if len(m) > 2:
            m[1:-1] = 0.5 * m[1:-1] + 0.25 * (m[:-2] + m[2:])
        return m

    def tangent(P, s_, sv):
        """Unit direction of polyline P at arc position sv, averaged over a few metres."""
        a, b = max(0.0, sv - 4.0), min(s_[-1], sv + 4.0)
        d = np.array([np.interp(b, s_, P[:, 0]) - np.interp(a, s_, P[:, 0]),
                      np.interp(b, s_, P[:, 1]) - np.interp(a, s_, P[:, 1])])
        return d / (np.linalg.norm(d) or 1.0)

    # At a junction the game cuts each piece back from the node to where its edge meets its
    # neighbour's edge, plus 2 m (corners.py, review/game_rules/junctions.md). A node placed
    # inside that cut leaves a piece shorter than its own junction, which the game draws as a
    # black triangle or with its lanes reversed. So the first node along each line leaving a
    # junction goes beyond the cut the corner rule gives there, plus JUNCTION_SLACK.
    import corners
    need = corners.junction_needs(ways, key, lambda w_: kinds[w_["kind"]]["ground"], reach=JUNCTION_REACH)

    def clear_of_junctions(marks, wi, c0, c1, L, P, s_):
        """Drop the inner marks that fall inside the cut at either end's junction, and put one
        back just past the cut where that leaves too long a gap. A mark stays where dropping it
        would leave a piece turning more than JUNCTION_TURN: one long piece round a tight bend
        kinks at its nodes, which is worse than a short one."""
        ns = need.get((wi, c0, 1), 0.0)
        ne = need.get((wi, c1, -1), 0.0)
        full_s, full_e = ns, ne
        # a longer cut is a shallow merge: moving nodes can't clear it, only a wider angle can
        ns, ne = (ns if ns <= JUNCTION_MOVE else 0.0), (ne if ne <= JUNCTION_MOVE else 0.0)
        if not ns and not ne:
            return marks
        most = JUNCTION_TURN_RAIL if kinds[ways[wi]["kind"]]["grade"] < 0.05 else JUNCTION_TURN
        ns, ne = (ns + JUNCTION_SLACK if ns else 0.0), (ne + JUNCTION_SLACK if ne else 0.0)
        inner = [m for m in marks[1:-1] if ns <= m <= L - ne]
        turn = lambda a_, b_: math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(tangent(P, s_, a_), tangent(P, s_, b_)))))))
        head = [m for m in marks[1:-1] if m < ns]
        while head and turn(0.0, inner[0] if inner else L) > most:
            inner.insert(0, head.pop())
        tail = [m for m in marks[1:-1] if m > L - ne and m not in inner]
        while tail and turn(inner[-1] if inner else 0.0, L) > most:
            inner.append(tail.pop(0))
        inner = sorted(set(inner))
        if ns and (inner[0] if inner else L - ne) - ns > SEG_LEN and ns < L - ne:
            inner.insert(0, ns)
        if ne and L - ne - (inner[-1] if inner else ns) > SEG_LEN and L - ne > ns:
            inner.append(L - ne)
        new = [marks[0]] + inner + [marks[-1]]
        # only worth it where the pieces at the junctions now clear their cuts; where the line
        # is too short for that anyway, dropping nodes only makes a longer piece that is still
        # eaten, and round a bend
        if new[1] - new[0] < (full_s + (full_e if len(new) == 2 else 0.0)) or new[-1] - new[-2] < full_e:
            return marks
        return np.array(new)

    nodes, segments, node_at = [], [], {}
    def node_for(x, z, target, weight, real=math.nan, own=None):
        # own: a node inside a stretch between junctions is never a junction, so it has a key of its own. Without
        # it a tunnel node that landed within SNAP of a street node above became that node, and
        # the street was pulled 26 m down into the Terrace Tunnel at (-4046, -2191).
        kx = (round(x / SNAP), round(z / SNAP)) if own is None else (round(x / SNAP), round(z / SNAP), own)
        if kx not in node_at:
            nodes.append({"x": x, "z": z, "g": float(ground(x, z)[0]), "target": target, "weight": weight,
                          "segs": [], "kinds": set(), "bridge": False, "tunnel": False, "real": real})
            node_at[kx] = len(nodes) - 1
        n_ = nodes[node_at[kx]]
        if math.isnan(n_["real"]):
            n_["real"] = real
        if weight > n_["weight"]:
            n_["target"], n_["weight"] = target, weight
        return node_at[kx]
    def real_y(w, s, L):
        """The real surface of a ground way at arc s where it really is on the ground, or NaN."""
        if w["bridge"] or w["tunnel"]:
            return math.nan
        return realstruct.ground_surface_at(w, s, L)
    for wi, w in enumerate(ways):
        pts = w["pts"]; ws = polyline_len(pts)
        cuts = [0] +[i for i in range(1, len(pts) - 1) if uses[key(pts[i])] > 1] + [len(pts) - 1]
        for c0, c1 in zip(cuts, cuts[1:]):
            P = np.array(pts[c0:c1 + 1]); s = ws[c0:c1 + 1] - ws[c0]; L = s[-1]
            if L < 0.5:
                continue
            follow = wi not in plan and kinds[w["kind"]]["grade"] >= FOLLOW_GRADE
            motorway = REAL_WEIGHT > 0 and TIE_KIND_GRADE < kinds[w["kind"]]["grade"] <= FOLLOW_GRADE
            # Track really on the ground takes its real surface too, in the same bounds. From
            # the lowest ground within 12 m, the Wairarapa Line along the harbour sat 1.6 to
            # 2.5 m under its real track, so SH2 beside it hovered over the rail's band, and
            # the Johnsonville line on its hillside benches was dug 5 to 7 m where the real
            # cutting is 3.5 to 4 m.
            track = REAL_WEIGHT > 0 and kinds[w["kind"]]["grade"] <= TIE_KIND_GRADE
            marks = place(P, s, L, follow, TIGHT_SEG if w.get("eased") else MIN_CURVE_SEG)
            if not w.get("role") and not w["tunnel"]:
                marks = clear_of_junctions(marks, wi, c0, c1, L, P, s)
            if w.get("role") == "slope":
                # a portal's slope is one segment: the game levels the land along each slope
                # segment from its deep end to its open end, and two short ones spike
                marks = np.array([0.0, L])
            elif w["tunnel"] and not w.get("role") and len(marks) == 2 and L >= 2 * MIN_SEG:
                # A tunnel short enough for one segment has its two nodes at the portals, which
                # sit in cuttings at ground level, so it got the ground piece and the game would
                # dig a cutting through the hill (the Karori Tunnel). A node inside the hill
                # gives two slope pieces, one from each portal.
                marks = np.array([0.0, L / 2, L])
            n = len(marks) - 1
            at = lambda sv: np.array([np.interp(sv, s, P[:, 0]), np.interp(sv, s, P[:, 1])])
            ids = []
            for sv in marks:
                x, z = at(sv)
                own = wi if 1e-6 < sv < L - 1e-6 else None
                if wi in plan:
                    y_ = float(plan[wi](ws[c0] + sv))
                    if not w["tunnel"]:
                        y_ = max(y_, SEA + SEA_CLEAR)
                    # a portal's planned heights are held firmly: the slope's 12 m fall and the
                    # tunnel's depth are what keep the game from heaping or digging the land
                    role = w.get("role")
                    ids.append(node_for(x, z, y_, 1e4 if role == "slope" else (40.0 if role == "tunnel" else 8.0), own=own))
                    if role in ("slope", "tunnel"):
                        nodes[ids[-1]]["hold"] = True
                elif (motorway or track) and not math.isnan(real_y(w, ws[c0] + sv, ws[-1])):
                    # A motorway carriageway or ramp really on the ground takes its real surface
                    # (structure.json, true-scale map only). The heightmap's 16 m cells can't
                    # show a road benched into a side slope: the lowest ground within 12 m put
                    # the lower carriageway 1.5 to 5.6 m under its real surface, and a ramp on
                    # the ground under its own nodes rode up the hillside beside it.
                    # But a line moved off its real bench into the hillside (separate.py), or
                    # benched where the heightmap shows only hillside, would cut a trench at
                    # its real height: the Johnsonville on-ramp stood 10.8 m under the
                    # heightmap at (-991, 4646). It aims no more than REAL_DIG under the
                    # ground it stands on. (Building such a node from the ground as before,
                    # untied, left 12 more pieces floating beside the lower line.)
                    # Nor does it aim more than REAL_FILL over that ground: a real embankment
                    # the heightmap lacks left one end over HANGING above the ground, the piece
                    # became the elevated one, and its other end was a deck on the ground
                    # (7642, 7763).
                    r_ = real_y(w, ws[c0] + sv, ws[-1])
                    g_ = float(ground(x, z)[0])
                    ids.append(node_for(x, z, max(min(max(r_, g_ - REAL_DIG), g_ + REAL_FILL), SEA + SEA_CLEAR),
                                        TRACK_REAL_WEIGHT if track else REAL_WEIGHT, r_, own))
                elif follow:
                    ids.append(node_for(x, z, max(float(ground(x, z)[0]), SEA + SEA_CLEAR), FOLLOW_WEIGHT,
                                        real_y(w, ws[c0] + sv, ws[-1]), own))
                else:
                    low = min(float(ground(x + dx, z + dz)[0])
                              for dx, dz in ((0, 0), (12, 0), (-12, 0), (0, 12), (0, -12)))
                    ids.append(node_for(x, z, max(low, SEA + SEA_CLEAR), 1.0, real_y(w, ws[c0] + sv, ws[-1]), own))
            for i in range(n):
                A, B = ids[i], ids[i + 1]
                if A == B:
                    continue
                M = at((marks[i] + marks[i + 1]) / 2)
                ctrl = 2 * M - (np.array([nodes[A]["x"], nodes[A]["z"]]) + np.array([nodes[B]["x"], nodes[B]["z"]])) / 2
                # directions leaving each end into the segment, for smooth joins later
                ta, tb = tangent(P, s, marks[i]), -tangent(P, s, marks[i + 1])
                segments.append({"a": A, "b": B, "ctrl": ctrl, "mid": M, "ta": ta, "tb": tb,
                                 "role": w.get("role"), "deep_is_b": w.get("deep_end") == "end",
                                 "kind": w["kind"], "bridge": w["bridge"], "tunnel": w["tunnel"],
                                 "drawn_level": not (w["bridge"] or w["tunnel"]), "rbt": bool(w.get("rbt")),
                                 "layer": w.get("layer", 1 if w["bridge"] else (-1 if w["tunnel"] else 0)),
                                 "wi": wi, "sa": float(ws[c0] + marks[i]), "sb": float(ws[c0] + marks[i + 1]),
                                 "walled": bool(w.get("walled"))})
                for n_ in (A, B):
                    nodes[n_]["segs"].append(len(segments) - 1); nodes[n_]["kinds"].add(w["kind"])
                    nodes[n_]["bridge"] |= w["bridge"]; nodes[n_]["tunnel"] |= w["tunnel"]

    # merge segments too short for the game: the end node joins the start node
    seglen = lambda sg: math.dist((nodes[sg["a"]]["x"], nodes[sg["a"]]["z"]), (nodes[sg["b"]]["x"], nodes[sg["b"]]["z"]))

    street = lambda s2: kinds[s2["kind"]]["grade"] > STREET_GRADE and not s2["rbt"]

    def triangle(sg):
        """A short segment closing a thin triangle: both its ends are reached from one node c.
        Returns (c, the segment from c to one end, the one from c to the other), or None.
        It counts when the two segments from c are of the same kind, the same way round, as
        where a ramp ends on two nodes a few metres apart that a short street joins
        (OpenStreetMap's two ways for the ramp's end at Ngauranga). Among city streets it also
        counts when the kinds or directions differ, so long as the triangle is thin: a one-way
        street drawn beside a two-way one for a few metres, or a divided street's two
        carriageways meeting a few metres apart in a Y junction. Its ends become one node and
        the doubled piece goes. Not on a roundabout, and not where the ends are meant to be at
        different heights."""
        A, B = sg["a"], sg["b"]
        if sg["rbt"] or abs(nodes[A]["target"] - nodes[B]["target"]) > TRIANGLE_DY:
            return None
        def links(n):
            out = {}
            for k2 in nodes[n]["segs"]:
                s2 = segments[k2]
                if s2 is sg or s2["rbt"]:
                    continue
                out.setdefault(s2["b"] if s2["a"] == n else s2["a"], []).append(k2)
            return out
        def angle(c):
            # the angle at c between the lines to the short segment's two ends, in degrees
            u = [np.array([nodes[n]["x"] - nodes[c]["x"], nodes[n]["z"] - nodes[c]["z"]]) for n in (A, B)]
            cos = float(np.dot(u[0], u[1])) / ((np.linalg.norm(u[0]) * np.linalg.norm(u[1])) or 1.0)
            return math.degrees(math.acos(max(-1.0, min(1.0, cos))))
        la, lb = links(A), links(B)
        for c in la:
            if c not in lb or c in (A, B):
                continue
            for ka in la[c]:
                for kb in lb[c]:
                    sa, sb = segments[ka], segments[kb]
                    if sa["kind"] == sb["kind"] and (sa["a"] == c) == (sb["a"] == c):
                        return c, ka, kb
                    if street(sg) and street(sa) and street(sb) and angle(c) < TRIANGLE_ANGLE:
                        return c, ka, kb
        return None

    def both_ways(kept, gone, corner=None):
        """Two one-way streets running opposite ways between the same two nodes, once merged, are
        one street both ways: the one kept becomes the two-way piece of its width. At Featherston
        Street, Thorndon Quay (in) and Featherston Street (out) start 9 m apart and became one
        node; keeping only the way out left six junctions that could be left but not entered.
        corner: for the two long sides of a thin triangle, the node they share; their other ends
        are not one node yet, so opposite means one leaves the corner and the other enters it."""
        if not (kept["kind"] in TWO_WAY_OF and gone["kind"] in TWO_WAY_OF
                and not kept["rbt"] and not gone["rbt"]):
            return
        if corner is None:
            opposite = kept["a"] == gone["b"] and kept["b"] == gone["a"]
        else:
            opposite = (kept["a"] == corner) != (gone["a"] == corner)
        if opposite:
            kept["kind"] = TWO_WAY_OF[kept["kind"]]

    def absorb(A, B, j):
        """Node B joins node A, and segment j between them goes (None if it has gone already)."""
        if j is not None:
            segments[j] = None
            nodes[A]["segs"].remove(j); nodes[B]["segs"].remove(j)
        for k2 in nodes[B]["segs"]:
            sg = segments[k2]
            if sg["a"] == B: sg["a"] = A
            if sg["b"] == B: sg["b"] = A
            nodes[A]["segs"].append(k2)
        for f in ("bridge", "tunnel"):
            nodes[A][f] |= nodes[B][f]
        nodes[A]["kinds"] |= nodes[B]["kinds"]; nodes[B]["segs"] = []
        seen = {}
        nodes[A]["segs"] = list(dict.fromkeys(nodes[A]["segs"]))   # a segment listed twice once merged
        # where two pieces now run between the same two nodes, the two-way one is looked at
        # first and so kept: keeping a one-way piece instead took away a movement at the Y
        # junction at (-2476,-4647), where traffic from the north had to go round the block
        nodes[A]["segs"].sort(key=lambda k2: segments[k2] is not None and segments[k2]["kind"] in ONE_WAY)
        for k2 in list(nodes[A]["segs"]):
            sg = segments[k2]
            if sg is None:
                continue
            pair = (min(sg["a"], sg["b"]), max(sg["a"], sg["b"]))
            if sg["a"] == sg["b"] or pair in seen:
                if pair in seen:
                    both_ways(segments[seen[pair]], sg)
                segments[k2] = None
                for n_ in {sg["a"], sg["b"]}:
                    nodes[n_]["segs"] = [x for x in nodes[n_]["segs"] if x != k2]
            else:
                seen[pair] = k2

    rank_of = {k_: r_ for r_, k_ in enumerate(priority)}
    knot_why = set()          # why knots were refused, listed with NET_DEBUG
    lim = {"reach": KNOT, "chain": KNOT_CHAIN, "dy": TRIANGLE_DY}     # the knot's limits (wider for eaten pieces)
    # on streets whose bends bends_fair laid, a merge of two pieces mustn't bring a pinched kerb back
    eased_r = lambda sg: (corners.half_width(kinds[sg["kind"]]["ground"])
                          if "wi" in sg and ways[sg["wi"]].get("eased") else None)

    def ring_knot(j):
        """Two roads meeting a roundabout a few metres apart along it (one's exit beside the
        next one's entry) leave a ring piece too short for the junctions at its ends, which the
        game draws as a sliver of ring: when ring segment j is shorter than RING_JOIN and each of
        its ends carries one road, the two roads meet the ring at one node, the end of the more
        important road (as knot returns it)."""
        sg = segments[j]
        A_, B_ = sg["a"], sg["b"]
        if seglen(sg) >= RING_JOIN:
            return None
        roads = []
        for n in (A_, B_):
            nd = nodes[n]
            off = [k2 for k2 in nd["segs"] if not segments[k2]["rbt"]]
            if len(nd["segs"]) != 3 or len(off) != 1 or nd["tunnel"] or nd.get("hold"):
                return None
            roads.append(off[0])
        if abs(nodes[A_]["target"] - nodes[B_]["target"]) > TRIANGLE_DY:
            return None
        if segments[roads[0]]["b" if segments[roads[0]]["a"] == A_ else "a"] == \
                segments[roads[1]]["b" if segments[roads[1]]["a"] == B_ else "a"]:
            return None           # one road's entry and exit: roundabout.py spaces those on purpose
        rk = lambda k2: rank_of.get(segments[k2]["kind"], 99)
        keep, gone = (A_, B_) if rk(roads[0]) <= rk(roads[1]) else (B_, A_)
        # the moved road must not then leave the ring alongside the other
        d = [np.asarray(segments[k2]["mid"], float) - (nodes[keep]["x"], nodes[keep]["z"]) for k2 in roads]
        cos_ = float(np.dot(d[0], d[1])) / ((np.linalg.norm(d[0]) * np.linalg.norm(d[1])) or 1.0)
        if cos_ > math.cos(math.radians(KNOT_ANGLE)):
            return None
        return keep, [gone], [j], []

    def knot(j):
        """One city intersection drawn as several junctions: segment j is on a way of street or
        ramp pieces, straight or through plain nodes, between two junctions closer than KNOT.
        Those two, and every other junction joined to them the same way, become one node if the
        junction they make is one the game can draw (see KNOT). Returns (the node kept, the nodes
        that join it, the segments between them that go), or None. Not on a roundabout, a
        motorway, a tunnel or a held portal node."""
        def no(why_):
            if os.environ.get("NET_DEBUG") and why_ not in knot_why:
                knot_why.add(why_)
                print(f"  knot not made: {why_}")
            return None
        ok = lambda s2: not s2["rbt"] and (street(s2) or "Ramp" in s2["kind"] or "Slip Road" in s2["kind"])
        other = lambda k2, n: segments[k2]["b"] if segments[k2]["a"] == n else segments[k2]["a"]
        xz = lambda n: (nodes[n]["x"], nodes[n]["z"])

        def walk(n, k_in):
            """Along the way leaving n by segment k_in through plain nodes: (the junction it
            reaches, its segments, its plain nodes, its length), or None."""
            if not ok(segments[k_in]):
                return None
            segs_, inner, total = [k_in], [], seglen(segments[k_in])
            m = other(k_in, n)
            while len(nodes[m]["segs"]) == 2:
                k2 = [x for x in nodes[m]["segs"] if x != k_in][0]
                if k2 in segs_ or not ok(segments[k2]):
                    return None
                inner.append(m); segs_.append(k2); total += seglen(segments[k2])
                k_in, m = k2, other(k2, m)
            if total >= lim["chain"] or len(nodes[m]["segs"]) < 3 or m == n:
                return None
            return m, segs_, inner, total

        def fit(n):
            # a junction that can join a knot
            return (not nodes[n]["tunnel"] and not nodes[n].get("hold")
                    and all(ok(segments[k2]) for k2 in nodes[n]["segs"]))

        sg = segments[j]
        if sg["rbt"]:
            return ring_knot(j)
        if not ok(sg) or seglen(sg) >= lim["chain"]:
            return None
        A_, B_ = sg["a"], sg["b"]
        while len(nodes[A_]["segs"]) == 2:       # j's way, from one junction to the other
            k2 = [x for x in nodes[A_]["segs"] if segments[x] is not sg][0]
            if not ok(segments[k2]) or k2 == j:
                return None
            sg, A_ = segments[k2], other(k2, A_)
        first = walk(A_, [x for x in nodes[A_]["segs"] if segments[x] is sg][0]) if len(nodes[A_]["segs"]) >= 3 else None
        if first is None:
            return None
        T1, T2 = A_, first[0]
        if math.dist(xz(T1), xz(T2)) >= lim["reach"]:
            return None
        if not (fit(T1) and fit(T2)):
            return None
        # the whole knot: every junction joined to it by a short way, close to one of it and with
        # one of them close to all the rest, to be the node kept; failing that, only those close
        # to all of it
        def level(ms):
            # the junctions' heights close enough to be one: a bridge deck's ends may differ more
            hs = [nodes[n]["target"] for n in ms]
            return max(hs) - min(hs) <= (max(KNOT_DY, lim["dy"]) if all(nodes[n]["bridge"] for n in ms) else lim["dy"])

        def grow(mode):
            members, internal = {T1, T2}, set(first[1])
            grew = True
            while grew:
                grew = False
                for n in sorted(members):
                    for k2 in nodes[n]["segs"]:
                        if k2 in internal:
                            continue
                        w = walk(n, k2)
                        if w is None:
                            continue
                        m = w[0]
                        if m in members:
                            internal |= set(w[1])
                        elif mode != "pair" and (fit(m) and (max if mode == "clique" else min)(math.dist(xz(m), xz(t)) for t in members) < lim["reach"]
                              and level(members | {m})):
                            members.add(m); internal |= set(w[1]); grew = True
            return members, internal
        centre = lambda ms: [n for n in sorted(ms) if all(math.dist(xz(n), xz(t)) < lim["reach"] for t in ms)]

        def leaving(k2, n):
            return segments[k2]["ta"] if segments[k2]["a"] == n else segments[k2]["tb"]

        def through(n, internal):
            # how well a road runs straight through n: the best rank of a kind that does, then
            # how straight
            ks = [k2 for k2 in nodes[n]["segs"] if k2 not in internal]
            best = (-math.inf, -1.0)
            for x_, k1 in enumerate(ks):
                for k2 in ks[x_ + 1:]:
                    st = -float(np.dot(leaving(k1, n), leaving(k2, n)))
                    r = -max(rank_of.get(segments[k1]["kind"], 99), rank_of.get(segments[k2]["kind"], 99))
                    best = max(best, (r if st > 0.87 else -math.inf, st))
            return best

        def judge(members, internal, keep):
            internal = set(internal)
            rest = lambda n: [k2 for k2 in nodes[n]["segs"] if k2 not in internal]
            P = np.array(xz(keep))

            # the junction it makes: at most KNOT_DEG roads, none leaving it under KNOT_ANGLE from
            # another, and each moved piece long enough for the cut the corner rule gives it
            legs = {}                 # far node -> (segment, direction, half width, length, moved)
            retype = []
            # Two roads from the knot to the same junction close together, side by side (a slip lane
            # beside the street it leaves, as at (-3740, -5550)), are one road
            # once the knot is one node. The two-way street stays and the one-way slip goes: the
            # node kept must be the street's end (at the T), not the slip's end along the main
            # road, so the knot is refused for a node whose road is the slip and judged again
            # from the other. Otherwise the one from the node kept stays, since it doesn't move.
            # The one kept is made two-way if the other ran the other way; between two that both
            # move, the two-way one, or the first made two-way if they run opposite ways.
            def onward(n, k2):
                segs_, m, k_in, total = [k2], other(k2, n), k2, seglen(segments[k2])
                while len(nodes[m]["segs"]) == 2 and total < KNOT_DOUBLE:
                    k3 = [x for x in nodes[m]["segs"] if x != k_in][0]
                    if k3 in segs_:
                        break
                    segs_.append(k3); total += seglen(segments[k3]); k_in, m = k3, other(k3, m)
                return m, segs_
            ways_ = [(n, k2) + onward(n, k2) for n in sorted(members) for k2 in rest(n)]
            gone_ways = set()
            for x_, (n1, k1, f1, s1) in enumerate(ways_):
                for n2, k2, f2, s2 in ways_[x_ + 1:]:
                    if (f1 != f2 or f1 in members or k1 in gone_ways or k2 in gone_ways
                            or len(nodes[f1]["segs"]) < 3 or not all(ok(segments[k3]) for k3 in s1 + s2)):
                        continue
                    d1 = np.asarray(segments[s1[min(1, len(s1) - 1)]]["mid"], float) - P
                    d2 = np.asarray(segments[s2[min(1, len(s2) - 1)]]["mid"], float) - P
                    cosd = float(np.dot(d1, d2)) / ((np.linalg.norm(d1) * np.linalg.norm(d2)) or 1.0)
                    if cosd < math.cos(math.radians(KNOT_DOUBLE_ANGLE)):
                        continue
                    one1, one2 = segments[k1]["kind"] in ONE_WAY, segments[k2]["kind"] in ONE_WAY
                    if (n1 == keep) != (n2 == keep):
                        # the street stays, not the slip beside it: if the road from the node
                        # kept is a one-way slip and the one from the node moved is a two-way
                        # street, this is the wrong node to keep; the T is the other one. (Two
                        # one-way roads are a divided road's carriageways or a ramp's branches,
                        # and either may stay.)
                        if (one1 if n1 == keep else one2) and not (one2 if n1 == keep else one1):
                            return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): the road kept to ({xz(f1)[0]:.0f}, {xz(f1)[1]:.0f}) would be the slip, not the street")
                        (kept_, _, one_k), (drop_, _, one_d) = sorted(
                            [(s1, n1 == keep, one1), (s2, n2 == keep, one2)], key=lambda t: not t[1])
                        opposite = (segments[k1]["a"] == n1) != (segments[k2]["a"] == n2)
                        if one_k and (not one_d or opposite):
                            if not all(segments[k3]["kind"] in TWO_WAY_OF for k3 in kept_):
                                continue
                            retype += kept_
                    else:
                        drop_, kept_ = (s1, s2) if (one1 and not one2) else (s2, s1)
                        if one1 and one2:
                            if (segments[k1]["a"] == n1) != (segments[k2]["a"] == n2):
                                if not all(segments[k3]["kind"] in TWO_WAY_OF for k3 in kept_):
                                    continue
                                retype += kept_
                    # not where that would leave a bend in the road through the far junction
                    left = [k3 for k3 in nodes[f1]["segs"] if k3 not in internal and k3 != drop_[-1]]
                    if len(left) == 2:
                        # as drawn: each piece leaves towards its curve's control point
                        u = [np.asarray(segments[k3]["ctrl"], float) - xz(f1) for k3 in left]
                        c_ = float(np.dot(u[0], u[1])) / ((np.linalg.norm(u[0]) * np.linalg.norm(u[1])) or 1.0)
                        if c_ > -math.cos(math.radians(KNOT_KINK)):
                            continue
                    gone_ways.add(drop_[0]); internal |= set(drop_)
            for n in sorted(members):
                for k2 in rest(n):
                    far = other(k2, n)
                    if far in members:
                        return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): a way would be left as a loop")
                    if n == keep:
                        d = leaving(k2, n)
                    else:
                        d = np.asarray(segments[k2]["mid"], float) - P
                        d = d / (np.linalg.norm(d) or 1.0)
                        # the piece swings about its far end; much of a swing bends the road
                        u0, u1 = np.subtract(xz(n), xz(far)), np.subtract(P, xz(far))
                        c_ = float(np.dot(u0, u1)) / ((np.linalg.norm(u0) * np.linalg.norm(u1)) or 1.0)
                        if math.degrees(math.acos(max(-1.0, min(1.0, c_)))) > KNOT_SWING:
                            lim["swung"] = (k2, far)
                            return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): the piece to ({xz(far)[0]:.0f}, {xz(far)[1]:.0f}) would swing too far")
                    hw = corners.half_width(kinds[segments[k2]["kind"]]["ground"])
                    leg = (k2, d, hw, math.dist(P, xz(far)), n != keep)
                    if far not in legs or leg[4] < legs[far][4]:
                        legs[far] = leg       # two pieces to one far node: one of them goes
            legs = list(legs.items())
            if len(legs) > KNOT_DEG:
                return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): too many roads")
            # a leg short enough to close a thin triangle with another (the triangle rule would
            # then merge its far end in too, and the road through the other could be left bent)
            fars = {f for f, _ in legs}
            for f, (k1, d1, h1, L1, m1) in legs:
                if L1 < TRIANGLE and any(other(k3, f) in fars for k3 in nodes[f]["segs"] if k3 != k1):
                    return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): a thin triangle would be left")
            for far, (k1, d1, h1, L1, m1) in legs:
                near = [(math.degrees(math.acos(max(-1.0, min(1.0, float(np.dot(d1, d2)))))), h2, m2, far2)
                        for far2, (k2, d2, h2, L2, m2) in legs if far2 != far]
                if not near:
                    continue
                th, h2, m2, far2 = min(near)
                if not (m1 or m2):
                    continue          # two roads of the kept junction, as they were
                if th < KNOT_ANGLE:
                    return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): roads to ({xz(far)[0]:.0f}, {xz(far)[1]:.0f}) and ({xz(far2)[0]:.0f}, {xz(far2)[1]:.0f}) would leave {th:.0f} degrees apart")
                need = corners.straight_cut(h1, h2, th) + (KNOT_PIECE if len(nodes[far]["segs"]) >= 3 else 0.0)
                if m1 and L1 < max(need, KNOT_PIECE):
                    return no(f"({xz(keep)[0]:.0f}, {xz(keep)[1]:.0f}): the piece to ({xz(far)[0]:.0f}, {xz(far)[1]:.0f}) would be {L1:.0f} m, its cut needs {need:.0f} m")
            return keep, sorted(members - {keep}), sorted(internal), retype

        # the whole knot if it can be one node, else the junctions close to all of it, else the
        # two; the node kept is the one on the more important road (see through) that can be
        for mode in ("chain", "clique", "pair"):
            members, internal = grow(mode)
            if not level(members):
                no(f"({xz(T1)[0]:.0f}, {xz(T1)[1]:.0f}): heights too far apart")
                continue
            for keep in sorted(centre(members), key=lambda n: through(n, internal), reverse=True):
                got = judge(members, internal, keep)
                if got:
                    return got
        return None

    tri, knots_done = [], []
    eaten_queue, eaten_done, eaten_far = None, 0, 0
    while True:
        def too_short(sg):
            L_ = seglen(sg)
            if L_ < MIN_SEG:
                return True
            if L_ < (TRIANGLE if street(sg) else TRIANGLE_OTHER) and triangle(sg):
                return True
            # one intersection drawn as two or three nodes a few metres apart (signals, slip
            # lanes, the ends of a divided road) is a knot of overlapping junctions in the game
            A_, B_ = nodes[sg["a"]], nodes[sg["b"]]
            return (L_ < JUNCTION_MERGE and len(A_["segs"]) >= 3 and len(B_["segs"]) >= 3
                    and len(A_["segs"]) + len(B_["segs"]) <= 8
                    and not (A_["bridge"] or B_["bridge"] or A_["tunnel"] or B_["tunnel"])
                    and all(kinds[segments[k2]["kind"]]["grade"] > STREET_GRADE and not segments[k2]["rbt"]
                            for k2 in A_["segs"] + B_["segs"]))
        short = sorted((seglen(sg), j) for j, sg in enumerate(segments) if sg is not None and too_short(sg))
        # the knots, after the merges above have all been made
        if not short:
            for L_, j in sorted((seglen(sg), j) for j, sg in enumerate(segments)
                                if sg is not None and seglen(sg) < KNOT_CHAIN):
                kn = knot(j)
                if kn:
                    short = [(L_, j)]
                    break
            if not short and any(w.get("eased") for w in ways):
                # On the streets tightbend.py has been over: a piece between two junctions that
                # their cuts leave nothing of (a staggered crossroads 30 m apart, the short side
                # of a triangle of streets) is drawn as pavement wedges across the lanes with the
                # crossings torn (the commonest fault seen in the 1.2x residential map, 6 December
                # 2026). Its two junctions become one, by the knot's own rules, from further
                # apart and with more between their heights (EATEN_KNOT, EATEN_DY).
                if eaten_queue is None:
                    import shortfix
                    res_ = shortfix._analyse(nodes, segments, kinds)
                    eaten_queue = [j for _, j in sorted(
                        (corners.span(r), j) for j, r in res_.items()
                        if segments[j] is not None and street(segments[j]) and "wi" in segments[j]
                        and ways[segments[j]["wi"]].get("eased") and seglen(segments[j]) < EATEN_CHAIN
                        and max(len(nodes[segments[j]["a"]]["segs"]), len(nodes[segments[j]["b"]]["segs"])) >= 3
                        and (max(r["cut_a"]) > 0 or max(r["cut_b"]) > 0) and corners.span(r) < corners.SPAN)]
                lim.update(reach=EATEN_KNOT, chain=EATEN_CHAIN, dy=EATEN_DY)
                while eaten_queue and not short:
                    j = eaten_queue.pop(0)
                    if segments[j] is None:
                        continue
                    for _ in range(4):
                        lim.pop("swung", None)
                        kn = knot(j)
                        # a piece that would swing too far about a plain node a few metres off
                        # (bends_fair's nodes are close together): the node goes, where the two
                        # pieces can be one, and the longer piece swings less
                        if (kn or "swung" not in lim
                                or not shortfix.take_out(nodes, segments, kinds, *lim["swung"], least=eased_r)
                                or segments[j] is None):
                            break
                        eaten_far += 1
                    lim.pop("swung", None)
                    if kn:
                        short = [(seglen(segments[j]), j)]
                        eaten_done += 1
                lim.update(reach=KNOT, chain=KNOT_CHAIN, dy=TRIANGLE_DY)
            if not short:
                break
            keep, gone, internal, retype = kn
            for k2 in retype:
                segments[k2]["kind"] = TWO_WAY_OF.get(segments[k2]["kind"], segments[k2]["kind"])
            knots_done.append((nodes[keep]["x"], nodes[keep]["z"], len(gone) + 1, max(math.dist(
                (nodes[keep]["x"], nodes[keep]["z"]), (nodes[g_]["x"], nodes[g_]["z"])) for g_ in gone)))
            for k2 in internal:
                for n_ in (segments[k2]["a"], segments[k2]["b"]):
                    nodes[n_]["segs"] = [x for x in nodes[n_]["segs"] if x != k2]
                segments[k2] = None
            # a moved piece leaves the kept node towards its old curve's control point, so its
            # curve runs from there into its old line instead of bulging out to keep the
            # direction it left the old node in
            Pk = np.array([nodes[keep]["x"], nodes[keep]["z"]])
            for g_ in gone:
                for k2 in nodes[g_]["segs"]:
                    d = np.asarray(segments[k2]["ctrl"], float) - Pk
                    if np.linalg.norm(d) > 1.0:
                        segments[k2]["ta" if segments[k2]["a"] == g_ else "tb"] = d / np.linalg.norm(d)
                absorb(keep, g_, None)
            continue
        j = short[0][1]; A, B = segments[j]["a"], segments[j]["b"]
        if MIN_SEG <= short[0][0] < (TRIANGLE if street(segments[j]) else TRIANGLE_OTHER) and triangle(segments[j]):
            tri.append((nodes[A]["x"], nodes[A]["z"], nodes[B]["x"], nodes[B]["z"], segments[j]["kind"]))
            # Once the short side's ends are one node, the two sides from c run between the
            # same two nodes and one of them goes. Choose it here rather than leave it to the
            # merge below, which keeps whichever comes first. Keep the side of the kind the
            # road carries on as beyond the triangle, so a two-way street with a one-way lane
            # drawn beside it for a few metres stays two-way; failing that, keep the longer
            # side, which is the direct line.
            c, ka, kb = triangle(segments[j])
            def through(k):
                near = set(nodes[c]["segs"]) | set(nodes[A]["segs"]) | set(nodes[B]["segs"])
                return (sum(segments[k2]["kind"] == segments[k]["kind"] for k2 in near - {j, ka, kb}),
                        seglen(segments[k]))
            kept, gone = (ka, kb) if through(ka) >= through(kb) else (kb, ka)
            for f in ("bridge", "tunnel"):
                segments[kept][f] |= segments[gone][f]
            both_ways(segments[kept], segments[gone], corner=c)
            for n_ in (segments[gone]["a"], segments[gone]["b"]):
                nodes[n_]["segs"] = [x for x in nodes[n_]["segs"] if x != gone]
            segments[gone] = None
        if short[0][0] >= MIN_SEG:
            # two junctions made one: keep the one a road runs straight through, so the
            # main road doesn't kink to reach the other
            def straight(n):
                d = [segments[k2]["ta"] if segments[k2]["a"] == n else segments[k2]["tb"]
                     for k2 in nodes[n]["segs"] if k2 != j]
                return max((-float(np.dot(d1, d2)) for x_, d1 in enumerate(d) for d2 in d[x_ + 1:]), default=-1.0)
            if straight(B) > straight(A):
                A, B = B, A
        absorb(A, B, j)
    if eaten_done:
        print(f"  {eaten_done} of them where the piece between two junctions was eaten by their cuts"
              + (f" ({eaten_far} plain node(s) beside them taken out first, so the piece moved swings less)" if eaten_far else ""))
    if knots_done:
        print(f"  {len(knots_done)} city intersection(s) drawn as several junctions made one: "
              + "; ".join(f"({x0:.0f},{z0:.0f}) {n_} within {d_:.0f} m" for x0, z0, n_, d_ in knots_done))
    if tri:
        print(f"  {len(tri)} thin triangle(s) closed, their short side's ends made one node: "
              + "; ".join(f"({x0:.0f},{z0:.0f})-({x1:.0f},{z1:.0f}) {k_}" for x0, z0, x1, z1, k_ in tri))
    # Once the knots and triangles are closed, a slip lane or a splitter island's two sides can
    # be left as two short lines of street between the same two junctions, one through a plain
    # node: at (-2563, -4794) a one-way slip ran beside the two-way street it bypasses, and the
    # two one-way sides of an island made a lens 40 m long that folded at 61 degrees. Their
    # pieces lie over each other and the junctions at both ends eat them. The street carries
    # both: a two-way line stays and the one-way lines beside it go; two one-way lines running
    # opposite ways become one two-way line (the shorter, the direct one).
    doubled = []
    def chains_from(n):
        """Each line of street leaving junction n through plain nodes to another junction within
        DOUBLE_LEN: (far junction, its segments in order, its plain nodes, length, the way
        traffic may go: +1 from n, -1 towards n, 0 both)."""
        out_ = []
        for k0 in nodes[n]["segs"]:
            ks, plain, L_, cur, way = [], [], 0.0, n, None
            k_ = k0
            while True:
                sg = segments[k_]
                if sg is None or not street(sg) or sg["tunnel"] or sg["bridge"] or sg.get("role"):
                    break
                nxt = sg["b"] if sg["a"] == cur else sg["a"]
                w_ = 0 if sg["kind"] not in ONE_WAY else (1 if sg["a"] == cur else -1)
                if way is None:
                    way = w_
                elif way != w_:
                    break
                ks.append(k_); L_ += seglen(sg)
                if L_ > DOUBLE_FAR or nxt == n:
                    break
                live = [x for x in nodes[nxt]["segs"] if segments[x] is not None]
                if len(live) >= 3:
                    out_.append((nxt, list(ks), list(plain), L_, way))
                    break
                if len(live) != 2 or nodes[nxt].get("hold"):
                    break
                plain.append(nxt); cur = nxt
                k_ = live[0] if live[1] == k_ else live[1]
        return out_
    for n in range(len(nodes)):
        if len([x for x in nodes[n]["segs"] if segments[x] is not None]) < 3:
            continue
        by_far = {}
        for ch in chains_from(n):
            if ch[0] > n:
                by_far.setdefault(ch[0], []).append(ch)
        for far, chs in by_far.items():
            if len(chs) < 2:
                continue
            # the lines longer than DOUBLE_LEN count only where they lie in another all the way
            def line_(c):
                q_, cur_ = [], n
                for k2 in c[1]:
                    sg2 = segments[k2]
                    fwd_ = sg2["a"] == cur_
                    P0_ = np.array([nodes[sg2["a"]]["x"], nodes[sg2["a"]]["z"]], float)
                    P2_ = np.array([nodes[sg2["b"]]["x"], nodes[sg2["b"]]["z"]], float)
                    C_ = np.asarray(sg2["ctrl"], float)
                    t_ = np.linspace(0, 1, 9)[:, None]
                    pts_ = (1 - t_) ** 2 * P0_ + 2 * (1 - t_) * t_ * C_ + t_ * t_ * P2_
                    q_.append(pts_ if fwd_ else pts_[::-1])
                    cur_ = sg2["b"] if fwd_ else sg2["a"]
                return np.concatenate(q_)
            def inside_(c, d):
                A_, B_ = line_(c), line_(d)
                far_ = float(np.max(np.min(np.linalg.norm(A_[:, None, :] - B_[None, :, :], axis=2), axis=1)))
                return far_ < (corners.half_width(kinds[segments[c[1][0]]["kind"]]["ground"])
                               + corners.half_width(kinds[segments[d[1][0]]["kind"]]["ground"]))
            if any(c[3] > DOUBLE_LEN for c in chs):
                short_ = [c for c in chs if c[3] <= DOUBLE_LEN]
                long_ = [c for c in chs if c[3] > DOUBLE_LEN]
                long_ = [c for c in long_ if any(d is not c and inside_(c, d) for d in chs)]
                chs = short_ + long_
                if len(chs) < 2:
                    continue
            two = [c for c in chs if c[4] == 0]
            if two:
                keep = min(two, key=lambda c: c[3])
            else:
                keep = min(chs, key=lambda c: c[3])
                if any(c[4] != keep[4] for c in chs):
                    for k2 in keep[1]:
                        segments[k2]["kind"] = TWO_WAY_OF.get(segments[k2]["kind"], segments[k2]["kind"])
            for c in chs:
                if c is keep:
                    continue
                for k2 in c[1]:
                    for n_ in (segments[k2]["a"], segments[k2]["b"]):
                        nodes[n_]["segs"] = [x for x in nodes[n_]["segs"] if x != k2]
                    segments[k2] = None
                doubled.append((nodes[n]["x"], nodes[n]["z"], round(c[3])))
    if doubled:
        print(f"  {len(doubled)} short line(s) of street doubling another between the same two junctions "
              f"dropped: " + "; ".join(f"({x0:.0f},{z0:.0f}) {L_} m" for x0, z0, L_ in doubled))
    # a plain node left inside a junction's cut makes a piece the junction eats (shortfix.py)
    if os.environ.get("NET_SHORTFIX", "1") != "0":
        import shortfix
        shortfix.dissolve(nodes, segments, kinds,
                          least=eased_r if any(w.get("eased") for w in ways) else None, ground=ground)
    # two ways drawn along the same stretch (a carriageway and the road it was merged into, a
    # link doubling a street) give two segments between the same two nodes, one on top of the
    # other in the game: keep the one of the kind that ranks first
    rank_ = {k_: r_ for r_, k_ in enumerate(priority)}
    best, dup = {}, 0
    for j, sg in enumerate(segments):
        if sg is None:
            continue
        pair = (min(sg["a"], sg["b"]), max(sg["a"], sg["b"]))
        k2 = best.get(pair)
        if k2 is None:
            best[pair] = j
            continue
        drop = j if rank_.get(sg["kind"], 99) >= rank_.get(segments[k2]["kind"], 99) else k2
        if drop == k2:
            best[pair] = j
        dsg = segments[drop]
        for f in ("bridge", "tunnel"):
            segments[best[pair]][f] |= dsg[f]
        both_ways(segments[best[pair]], dsg)
        segments[drop] = None
        for n_ in (dsg["a"], dsg["b"]):
            nodes[n_]["segs"] = [x for x in nodes[n_]["segs"] if x != drop]
        dup += 1
    if dup:
        print(f"  {dup} segment(s) doubling another between the same two nodes dropped")
    keep_seg = [j for j, sg in enumerate(segments) if sg is not None]
    seg_new = {j: i for i, j in enumerate(keep_seg)}
    keep_node = [i for i, n_ in enumerate(nodes) if n_["segs"]]
    node_new = {i: k2 for k2, i in enumerate(keep_node)}
    segments = [segments[j] for j in keep_seg]
    for sg in segments:
        sg["a"], sg["b"] = node_new[sg["a"]], node_new[sg["b"]]
    nodes = [nodes[i] for i in keep_node]
    for n_ in nodes:
        n_["segs"] = [seg_new[j] for j in n_["segs"]]

    # Where a line simply carries on through a node, both segments leave it in exactly
    # opposite directions, so the road has no kink there. Then each segment's curve is set by
    # the directions at its two ends: its control point is where those two lines meet.
    def leave(j, n):
        sg = segments[j]
        return "ta" if sg["a"] == n else "tb"
    for n, n_ in enumerate(nodes):
        if len(n_["segs"]) != 2:
            continue
        j, k = n_["segs"]
        dj, dk = segments[j][leave(j, n)], segments[k][leave(k, n)]
        if float(np.dot(dj, -dk)) < 0.5:          # a real corner, sharper than 60 degrees
            continue
        t = dj - dk; t = t / (np.linalg.norm(t) or 1.0)
        segments[j][leave(j, n)], segments[k][leave(k, n)] = t, -t
    for sg in segments:
        A = np.array([nodes[sg["a"]]["x"], nodes[sg["a"]]["z"]]); B = np.array([nodes[sg["b"]]["x"], nodes[sg["b"]]["z"]])
        ta, tb = sg["ta"], sg["tb"]
        chord = float(np.linalg.norm(B - A))
        den = ta[0] * (-tb[1]) - ta[1] * (-tb[0])
        if abs(den) < 1e-3:                         # parallel ends: a straight piece
            if float(np.dot(ta, B - A)) > 0.99 * chord:
                sg["ctrl"] = (A + B) / 2
            continue
        r = B - A
        sa = (r[0] * (-tb[1]) - r[1] * (-tb[0])) / den
        sb = (ta[0] * r[1] - ta[1] * r[0]) / den
        if 0.05 * chord < sa < 1.2 * chord and 0.05 * chord < sb < 1.2 * chord:
            sg["ctrl"] = A + sa * ta
    # NET_PINCH_AT="x,z;x,z" logs the road pieces near each point, with their kerbs, here and at
    # four later points of the build (shortfix.pinch_trace), and NET_PINCH_SNAP=folder keeps the
    # network as it stands before unpinch, to try unpinch on without a whole build (diagnostics)
    import shortfix as _sf
    _sf.pinch_trace(nodes, segments, kinds, "pre-unpinch")
    if os.environ.get("NET_PINCH_SNAP") and write:
        import pickle
        with open(os.path.join(os.environ["NET_PINCH_SNAP"], os.path.basename(out) + ".unpinch.pkl"), "wb") as fh_:
            pickle.dump({"nodes": nodes, "segments": segments, "kinds": kinds,
                         "eased": [bool(w.get("eased")) for w in ways]}, fh_)
    # on the versions with local streets, a piece whose curve folds its inner kerb has the
    # direction at one end turned to share the bend with the piece beyond, or the node there
    # moved off the corner (shortfix.unpinch). Every road piece is looked at, not only the
    # streets tightbend.py has been over: until 10 December 2026 the main roads' pinches were
    # left (-490,954 on the 1.75x residential map, -24,-311 and 484,5948 on 1.5x, Oneway Road)
    if any(w.get("eased") for w in ways) and os.environ.get("NET_UNPINCH", "1") != "0":
        import shortfix
        # a turn over MAX_TURN is shared out only on the eased streets, as before: on a ramp it
        # kept a 10 m HighwayRamp piece at Ngauranga (2639,4896 on true scale) that is
        # otherwise eaten and taken out, left too short for its cuts (10 December 2026)
        shortfix.unpinch(nodes, segments, kinds, lambda sg: "wi" in sg and "Track" not in kinds[sg["kind"]]["ground"],
                         share=lambda sg: "wi" in sg and bool(ways[sg["wi"]].get("eased")), fillet=write)

    _sf.pinch_trace(nodes, segments, kinds, "post-unpinch")

    # smooth heights along the network. At 16 m per cell the terrain under a road at the foot of
    # a slope includes some of the hill, so each ground node starts from the lowest ground within
    # one cell. Nodes are averaged with their neighbours, then any segment steeper than its limit
    # is eased. Bridge and tunnel nodes are held close to their planned heights.
    nseg = len(segments)
    seg_a = np.array([sg["a"] for sg in segments], int); seg_b = np.array([sg["b"] for sg in segments], int)
    tgt = np.array([n_["target"] for n_ in nodes]); wt = np.array([n_["weight"] for n_ in nodes])
    pinned = np.array([bool(n_.get("hold")) for n_ in nodes], bool)
    # each node's neighbours as a table, one column per slot, padded with a pointer to a zero.
    # Adding the columns left to right sums them in the same order as a loop would.
    nbrs = [[] for _ in nodes]
    for sg in segments:
        nbrs[sg["a"]].append(sg["b"]); nbrs[sg["b"]].append(sg["a"])
    deg = np.array([len(v) for v in nbrs], float)
    nbr_tab = np.full((len(nodes), max(len(v) for v in nbrs)), len(nodes), int)
    for i, v in enumerate(nbrs):
        nbr_tab[i, :len(v)] = v
    # a portal's slope falls 12 m whatever the line's grade (portals.py)
    allow = [math.inf if sg["role"] == "slope" else kinds[sg["kind"]]["grade"] * seglen(sg) for sg in segments]
    # The game gives each corner of a piece its node's height, so a piece climbs its whole
    # height between the corners that the junctions (or bends) at its ends leave it, not along
    # its length: a 20 m piece of a 20% street cut back 15 m at a junction climbs 4 m in 5,
    # and the game shows a ramp of pavement with the ground through it (check_net's toosteep,
    # "corner to corner", 49 on the 1.2x residential map). On the streets tightbend.py has been
    # over, a piece climbs no more than CORNER_GRADE over what is left of it, measured as
    # check_net does: the street eases off through the junction, as real ones do.
    if any(w.get("eased") for w in ways):
        import shortfix
        res_ = shortfix._analyse(nodes, segments, kinds)
        mix = 0.6       # checks_extra.SPAN_EDGE
        for j, sg in enumerate(segments):
            # a roundabout's own pieces too (tightbend.py leaves rings alone, so they are never
            # eased): a ring climbing round to a deck bunched its fall at its kind's grade on the
            # pieces beside a junction, and the junction's cuts left a few metres of one (the
            # Johnsonville roundabout on true scale primary, 2.6 m in 3.9 m). With the corner
            # limit the settling shares the fall out over the ring's other pieces
            ring = sg.get("rbt") and kinds[sg["kind"]]["grade"] > STREET_GRADE
            if (sg.get("role") or "wi" not in sg or not (ways[sg["wi"]].get("eased") or ring)
                    or j not in res_):
                continue
            r = res_[j]
            e1 = r["edge"][0] - r["cut_a"][0] - r["cut_b"][1]
            e2 = r["edge"][1] - r["cut_a"][1] - r["cut_b"][0]
            span = min(mix * e1 + (1 - mix) * e2, mix * e2 + (1 - mix) * e1, seglen(sg))
            allow[j] = min(allow[j], CORNER_GRADE * max(span, CORNER_SPAN))
    allow_arr = np.array(allow)
    node_segs = [n_["segs"] for n_ in nodes]
    wall_box = []       # the lowest and highest each node may settle, once wall_ties has run
    no_lower, no_higher = set(), set()   # nodes wall_ties finds under or over a wall too high to close

    def settle():
        y = tgt.copy()
        for _ in range(200):
            ypad = np.append(y, 0.0)
            s = ypad[nbr_tab[:, 0]]
            for c in range(1, nbr_tab.shape[1]):
                s = s + ypad[nbr_tab[:, c]]
            if len(TI):
                # each tied node is also drawn to the line beside it, at the point beside it,
                # unless either has since been held for a crossing
                live = TC * ~(pinned[TI] | pinned[TA] | pinned[TB])
                beside = (1 - TT) * y[TA] + TT * y[TB] + TD
                y = ((wt * tgt + s + np.bincount(TI, live * beside, minlength=len(y)))
                     / (wt + deg + np.bincount(TI, live, minlength=len(y))))
            else:
                y = (wt * tgt + s) / (wt + deg)
            if wall_box:
                # a node with a wall tie stays within WALL_MOVE of where it settled without one,
                # unless it has since been held for a crossing (wall_ties)
                y = np.where(pinned, y, np.clip(y, wall_box[0], wall_box[1]))
        # Ease every segment steeper than its limit, in segment order, pass after pass, until a
        # pass changes nothing. A segment can only become too steep again when one of its nodes
        # moves, so each pass looks only at those segments; it gives the same heights as
        # checking every segment every time.
        yl = y.tolist(); pin = pinned.tolist()
        heap = np.nonzero(np.abs(y[seg_a] - y[seg_b]) > allow_arr + 1e-3)[0].tolist()
        queued = set(heap)
        for _ in range(400):
            if not heap:
                break
            later = set()
            while heap:
                j = heapq.heappop(heap); queued.discard(j)
                A, B = seg_a[j], seg_b[j]
                dy = yl[A] - yl[B]
                if abs(dy) > allow[j] + 1e-3:
                    over = abs(dy) - allow[j]
                    # a node held for a crossing stays put and the other end gives way
                    fa = 0.0 if pin[A] and not pin[B] else (1.0 if pin[B] and not pin[A] else 0.5)
                    sign = 1.0 if dy > 0 else -1.0
                    yl[A] -= over * fa * sign; yl[B] += over * (1 - fa) * sign
                    for n_ in (A, B):
                        for k in node_segs[n_]:
                            if k <= j:
                                later.add(k)
                            elif k not in queued:
                                heapq.heappush(heap, k); queued.add(k)
            heap = sorted(later); queued = set(later)
        return np.array(yl)

    # each segment as a short 3D polyline along its curve: (segments, 9, 2) plan points and
    # (segments, 9) heights
    t9 = np.linspace(0, 1, 9)[None, :, None]
    Axz = np.array([[[nodes[sg["a"]]["x"], nodes[sg["a"]]["z"]]] for sg in segments]).reshape(nseg, 1, 2)
    Bxz = np.array([[[nodes[sg["b"]]["x"], nodes[sg["b"]]["z"]]] for sg in segments]).reshape(nseg, 1, 2)
    Cxz = np.array([sg["ctrl"] for sg in segments], float).reshape(nseg, 1, 2)
    XZ = (1 - t9) ** 2 * Axz + 2 * (1 - t9) * t9 * Cxz + t9 ** 2 * Bxz
    # the height the game draws at those points (and at 17), with each piece as the ground one
    # until the pieces are chosen (game_profile)
    prof = game_profile(nodes, segments, kinds)

    def side_ties(streets=False):
        """Ties between motorway lines running side by side on the ground, for settle(): arrays
        of (node, the two nodes of the piece beside it, how far along that piece the point beside
        the node is, weight, real height difference).

        A carriageway takes the lowest ground near it and a ramp used to take the ground under
        its own nodes, so on a side slope a ramp rode 2 to 7 m above the carriageway it runs
        beside, and two carriageways of one motorway sat at their own heights (atlas cause A).
        The real lane is level with the road beside it, and in the game the lower piece's band
        cuts the ground from under the higher one. Each node of a ground motorway piece or ramp
        is tied to the nearest such piece on each side that runs within TIE_ANGLE of it with its
        edge within TIE_REACH (fading over TIE_FADE). Where structure.json has both real
        surfaces the tie keeps their real difference, and fades out as that passes TIE_REAL: a
        ramp really climbing away to an overbridge is let go. Bridges, tunnels, portals and
        streets are not tied, and nor is track (its grades leave it no room).

        With streets, the same for the streets tightbend.py has been over, street to street:
        the two legs of a hairpin, or two streets running side by side up a hillside, each
        follow their own ground, and where their edges are closer than the band the game
        levels beside a piece the lower one's band takes the ground from under the higher
        one's edge, so the sky shows under it (check_net's wall). Tied, the two stand nearer
        one height while they are that close, as on a shared bench."""
        from scipy.spatial import cKDTree
        empty = (np.zeros(0, int), np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0), np.zeros(0))
        if streets:
            tied = lambda sg: (not sg["bridge"] and not sg["tunnel"] and not sg["role"] and not sg["rbt"]
                               and kinds[sg["kind"]]["grade"] > STREET_GRADE
                               and "wi" in sg and bool(ways[sg["wi"]].get("eased")))
        else:
            tied = lambda sg: (not sg["bridge"] and not sg["tunnel"] and not sg["role"] and not sg["rbt"]
                               and TIE_KIND_GRADE < kinds[sg["kind"]]["grade"] <= FOLLOW_GRADE)
        weight = STREET_TIE if streets else TIE_WEIGHT
        S = np.array([j for j, sg in enumerate(segments) if tied(sg)], int)
        if len(S) < 2:
            return empty
        in_S = {int(j): k for k, j in enumerate(S)}
        hw = np.array([hw_of(segments[j]["kind"]) for j in S])
        Q = XZ[S]                                            # (pieces, 9, 2)
        tree = cKDTree(Q.reshape(-1, 2))
        reach = 2 * float(hw.max()) + TIE_REACH + TIE_FADE + 12.0
        cos_ = math.cos(math.radians(TIE_ANGLE))
        out = []
        # NET_TIE_AT="x,z;x,z" lists the ties within 80 m of each point (a diagnostic)
        tie_at = [tuple(float(c_) for c_ in q.split(",")) for q in os.environ.get("NET_TIE_AT", "").split(";") if q]
        for i, n_ in enumerate(nodes):
            own = [j for j in n_["segs"] if j in in_S]
            if not own or n_["bridge"] or n_["tunnel"] or n_.get("hold"):
                continue
            p = np.array([n_["x"], n_["z"]])
            sg0 = segments[own[0]]
            u = np.asarray(sg0["ta"] if sg0["a"] == i else sg0["tb"], float)
            u = u / (np.linalg.norm(u) or 1.0)
            hw_i = max(hw[in_S[j]] for j in own)
            near_ = {e for j in n_["segs"] for e in (segments[j]["a"], segments[j]["b"])} if streets else ()
            best = {}
            for k in {int(q) // 9 for q in tree.query_ball_point(p, reach)}:
                j = int(S[k])
                if j in n_["segs"]:
                    continue
                if streets and (segments[j]["a"] in near_ or segments[j]["b"] in near_):
                    continue          # the next piece along its own line, round a bend
                A0, A1 = Q[k, :-1], Q[k, 1:]
                d = A1 - A0
                f = np.clip(((p - A0) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
                C = A0 + f[:, None] * d
                dist = np.hypot(*(C - p).T)
                m = int(dist.argmin())
                off = C[m] - p
                D = float(dist[m])
                # beside the node, not further along its own line or past the other's end
                if D < 2.0 or abs(float(off @ u)) > 0.5 * D:
                    continue
                tk = d[m] / (np.linalg.norm(d[m]) or 1.0)
                if abs(float(tk @ u)) < cos_:
                    continue
                c = 1.0 - (D - hw_i - hw[k] - TIE_REACH) / TIE_FADE
                if c <= 0:
                    continue
                side = 1 if u[0] * off[1] - u[1] * off[0] > 0 else -1
                if side not in best or D < best[side][0]:
                    best[side] = (D, j, (m + float(f[m])) / 8, min(c, 1.0))
            for D, j, t, c in best.values():
                a_, b_ = segments[j]["a"], segments[j]["b"]
                ri, ra, rb = n_["real"], nodes[a_]["real"], nodes[b_]["real"]
                delta = 0.0
                if not (math.isnan(ri) or math.isnan(ra) or math.isnan(rb)):
                    delta = ri - ((1 - t) * ra + t * rb)
                    c *= min(1.0, max(0.0, 1.0 - (abs(delta) - TIE_REAL) / TIE_REAL_FADE))
                if streets:
                    apart = abs(n_["target"] - ((1 - t) * nodes[a_]["target"] + t * nodes[b_]["target"]))
                    c *= min(1.0, max(0.0, 1.0 - (apart - STREET_TIE_MOST) / STREET_TIE_FADE))
                if tie_at and min(math.hypot(n_["x"] - qx, n_["z"] - qz) for qx, qz in tie_at) < 80:
                    print(f"    tie at ({n_['x']:.0f}, {n_['z']:.0f}) {'/'.join(sorted(n_['kinds']))}: target {n_['target']:.1f} "
                          f"weight {n_['weight']:g}, ground {n_['g']:.1f}, real {ri:.1f}; beside it {segments[j]['kind']} "
                          f"{D:.1f} m away, targets {nodes[a_]['target']:.1f} and {nodes[b_]['target']:.1f}, real {ra:.1f} "
                          f"and {rb:.1f}; real difference {delta:.1f}, tie weight {c * TIE_WEIGHT:.2f}")
                if c > 0:
                    out.append((i, a_, b_, t, c * weight, delta))
        if not out:
            return empty
        cols = list(zip(*out))
        print(f"  {len(set(cols[0]))} node(s) of {'streets' if streets else 'motorway lines'} running side by side tied to the height of the line beside them")
        return tuple(np.array(c_, int) for c_ in cols[:3]) + tuple(np.array(c_, float) for c_ in cols[3:])
    TI, TA, TB, TT, TC, TD = side_ties()
    if STREET_TIE > 0 and any(w.get("eased") for w in ways):
        TI, TA, TB, TT, TC, TD = (np.concatenate(c_) for c_ in zip((TI, TA, TB, TT, TC, TD), side_ties(streets=True)))

    def wall_ties(y0):
        """More ties for settle(), in side_ties' form, between a street and any ground piece it
        runs beside or past, at any angle, that would leave one of them on a wall: their edges
        closer than the band the game levels beside a piece (WALL_GAP) and, at the heights y0
        that settle() gives without these ties, more than WALL_FROM apart in height.

        In a city the lower piece's band takes the ground from under the higher road's edge
        (the lowest level wins), and the road's slab hangs over the drop with the sky showing
        under it once the drop is more than the slab's own side hides, about 2 m (check_net's
        wall; seen at 17 of the 20 worst on the 1.5x residential map, most of them only 2 to
        4 m apart in height: Kio Road over Kio Crescent, Thane Road under Robieson Street,
        Palliser Road's hairpin). Most are the two arms of a fork or the two legs of a
        hairpin, each following its own ground on a side slope, where the real streets share
        a bench or a low wall. The tie draws the two towards WALL_KEEP apart, the higher one
        still the higher, while they are that close. Pairs over WALL_MOST apart are left
        alone, as a real retaining wall or bank too high to level away. A motorway, ramp,
        bridge end or other piece that isn't a free street keeps its height and only the
        street moves. Places within WALL_NODE of a junction the two share, or are one piece
        from, are not judged, as in the check: the junction holds them together there.

        It looks from nine points along each street piece, not only from its nodes: two long
        pieces come closest at their middles as often as not (Roseneath Terrace over Palliser
        Road, 2077, 941 on the 1.5x map). A point between the nodes ties both of them, each
        by its share, keeping the piece's own fall between them. Heights along a piece follow
        the game's curve, level at both ends (3t^2 - 2t^3), which is up to a tenth of the
        piece's fall away from the straight line.

        How far a tied node may go is settled where this is called: no further than WALL_MOVE
        from y0, and no further than WALL_OFF from its own land."""
        from scipy.spatial import cKDTree
        empty = (np.zeros(0, int), np.zeros(0, int), np.zeros(0, int), np.zeros(0), np.zeros(0), np.zeros(0))
        on_ground = lambda sg: not sg["bridge"] and not sg["tunnel"] and not sg["role"]
        G = np.array([j for j, sg in enumerate(segments) if on_ground(sg)], int)
        if len(G) < 2:
            return empty
        street = lambda sg: kinds[sg["kind"]]["grade"] > STREET_GRADE and not sg["rbt"] and on_ground(sg)
        is_street = [street(sg) for sg in segments]
        free = [not (n_["bridge"] or n_["tunnel"] or n_.get("hold")) and all(is_street[o] for o in n_["segs"])
                for n_ in nodes]
        hw = np.array([hw_of(segments[j]["kind"]) for j in G])
        Q = XZ[G]                                            # (pieces, 9, 2)
        reach = 2 * float(hw.max()) + WALL_GAP
        hits = cKDTree(Q.reshape(-1, 2)).query_ball_point(Q.reshape(-1, 2), reach)
        ease = lambda t: t * t * (3 - 2 * t)
        close = {}
        def close_nodes(j):
            # the nodes of piece j and of the pieces that meet it
            if j not in close:
                close[j] = {e for n_ in (segments[j]["a"], segments[j]["b"]) for o in nodes[n_]["segs"]
                            for e in (segments[o]["a"], segments[o]["b"])}
            return close[j]
        out, places = [], set()
        Yg = prof.heights(y0, 9) if prof.gp is not None else None   # the game's heights at the nine points
        for ku, j in enumerate(G.tolist()):
            su = segments[j]
            au, bu = su["a"], su["b"]
            if not is_street[j] or not (free[au] or free[bu]):
                continue
            for s in range(9):
                p = Q[ku, s]
                tu = ease(s / 8)
                yu = float(Yg[j, s]) if Yg is not None else (1 - tu) * y0[au] + tu * y0[bu]
                for k in {q // 9 for q in hits[ku * 9 + s]}:
                    if k == ku:
                        continue
                    i = int(G[k])
                    sv = segments[i]
                    av, bv = sv["a"], sv["b"]
                    if {au, bu} & {av, bv}:
                        continue
                    A0, A1 = Q[k, :-1], Q[k, 1:]
                    d = A1 - A0
                    f = np.clip(((p - A0) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
                    dist = np.hypot(*(A0 + f[:, None] * d - p).T)
                    m = int(dist.argmin())
                    if float(dist[m]) - hw[ku] - hw[k] >= WALL_GAP:
                        continue
                    tv = ease((m + float(f[m])) / 8)
                    yv_ = (float(Yg[i, m] + float(f[m]) * (Yg[i, m + 1] - Yg[i, m])) if Yg is not None
                           else (1 - tv) * y0[av] + tv * y0[bv])
                    dy = yu - yv_
                    if abs(dy) <= WALL_FROM:
                        continue
                    if any(math.hypot(nodes[e]["x"] - p[0], nodes[e]["z"] - p[1]) < WALL_NODE + hw[ku]
                           for e in close_nodes(j) & close_nodes(i)):
                        continue
                    if abs(dy) > WALL_MOST:
                        # a wall too high to close: the street at least goes no further from it,
                        # whatever ties it on its other side (the middle leg of Palliser Road's
                        # zig-zag came 1 m down to the leg below and left the one above 4.7 m up)
                        (no_higher if dy > 0 else no_lower).update((au, bu))
                        continue
                    for e, c in ((au, 1 - tu), (bu, tu)):
                        if c >= 0.05 and free[e]:
                            # settle() reads the point beside as the share tv between its nodes;
                            # the game's height there differs from that by yv_ - lin_, kept here
                            lin_ = (1 - tv) * y0[av] + tv * y0[bv]
                            out.append((e, av, bv, tv, WALL_TIE * c,
                                        math.copysign(WALL_KEEP, dy) + y0[e] - yu + (yv_ - lin_)))
                            places.add((min(i, j), max(i, j)))
        if not out:
            return empty
        cols = list(zip(*out))
        print(f"  {len(set(cols[0]))} street node(s) at {len(places)} place(s) drawn towards the height of a piece "
              f"beside them, {WALL_FROM:g} to {WALL_MOST:g} m higher or lower with under {WALL_GAP:g} m of land between")
        return tuple(np.array(c_, int) for c_ in cols[:3]) + tuple(np.array(c_, float) for c_ in cols[3:])
    if WALL_TIE > 0 and any(w.get("eased") for w in ways):
        y_free = settle()
        ties_ = wall_ties(y_free)
        TI, TA, TB, TT, TC, TD = (np.concatenate(c_) for c_ in zip((TI, TA, TB, TT, TC, TD), ties_))
        # Each tied node keeps within WALL_MOVE of its height without the ties: three or four
        # legs of a zig-zag tied leg to leg would otherwise close up like a concertina, the top
        # one coming down by all the gaps at once (7 m cuttings on the 1.75x map). And it goes no
        # further than WALL_OFF from its own land, unless it was already: on a side slope the
        # upper street is often cut in as far as it should go, and then the lower one comes up
        # to it (without this, 5 to 7 new scars in check_net on each map)
        box = np.full(len(nodes), np.inf)
        box[ties_[0]] = WALL_MOVE
        land = np.array([n_["g"] for n_ in nodes])
        wall_box[:] = [np.maximum(y_free - box, np.minimum(y_free, land - WALL_OFF)),
                       np.minimum(y_free + box, np.maximum(y_free, land + WALL_OFF))]
        # nor further from a piece beside it that is too far above or below to tie
        wall_box[0][sorted(no_lower)] = y_free[sorted(no_lower)]
        wall_box[1][sorted(no_higher)] = y_free[sorted(no_higher)]

    def cell_keys(xz):
        """The 60 m cells each line's straight pieces touch, as (cell, line) pairs without
        repeats. A piece counts in every cell its bounding box reaches: two lines crossing near
        a cell corner can each have all their points in the two cells the other one misses."""
        lo = np.floor_divide(np.minimum(xz[:, :-1], xz[:, 1:]), 60).astype(np.int64)
        hi = np.floor_divide(np.maximum(xz[:, :-1], xz[:, 1:]), 60).astype(np.int64)
        cx = np.stack([lo[..., 0], hi[..., 0], lo[..., 0], hi[..., 0]], -1)
        cz = np.stack([lo[..., 1], lo[..., 1], hi[..., 1], hi[..., 1]], -1)
        key_ = ((cx + 1000) * 4000 + (cz + 1000)).reshape(len(xz), -1)
        line = np.broadcast_to(np.arange(len(xz))[:, None], key_.shape)
        both = np.unique(np.stack([key_.ravel(), line.ravel()], 1), axis=0)
        return both[:, 0], both[:, 1]

    def join(cA, iA, cB, iB):
        """Every (iA, iB) pair whose cells match."""
        order = np.argsort(cB, kind="stable"); cBs, iBs = cB[order], iB[order]
        lo = np.searchsorted(cBs, cA, "left"); cnt = np.searchsorted(cBs, cA, "right") - lo
        rep = np.repeat(np.arange(len(cA)), cnt)
        offs = np.arange(int(cnt.sum())) - np.repeat(np.cumsum(cnt) - cnt, cnt)
        return iA[rep], iBs[lo[rep] + offs]

    # which pieces could cross: those with points in the same 60 m cell. Pieces that share a
    # node meet there rather than cross.
    cs, ids = cell_keys(XZ)
    pj, pk = join(cs, ids, cs, ids)
    keep = pj < pk
    pj, pk = pj[keep], pk[keep]
    keep = ~((seg_a[pj] == seg_a[pk]) | (seg_a[pj] == seg_b[pk]) | (seg_b[pj] == seg_a[pk]) | (seg_b[pj] == seg_b[pk]))
    s_pairs = np.unique(np.stack([pj[keep], pk[keep]], 1), axis=0).reshape(-1, 2)
    if others3d:
        OXZ = np.array([[(p[0], p[2]) for p in o] for o in others3d], float)
        OY = np.array([[p[1] for p in o] for o in others3d], float)
        OUP = np.array([getattr(o, "upper", False) for o in others3d], bool)
        co, io = cell_keys(OXZ)
        oj, ok_ = join(cs, ids, co, io)
        o_pairs = np.unique(np.stack([oj, ok_], 1), axis=0).reshape(-1, 2)
    else:
        OXZ, OY, OUP = np.zeros((0, 9, 2)), np.zeros((0, 9)), np.zeros(0, bool)
        o_pairs = np.zeros((0, 2), int)
    # one list in a fixed order: by this file's segment, then the other piece, then other
    # files' pieces before this file's
    allp = np.concatenate([o_pairs, s_pairs])
    what = np.concatenate([np.zeros(len(o_pairs), int), np.ones(len(s_pairs), int)])
    order = np.lexsort((what, allp[:, 1], allp[:, 0]))
    allp, what = allp[order], what[order]
    PXZ = XZ[allp[:, 0]]
    QXZ = np.where(what[:, None, None] == 1, XZ[np.minimum(allp[:, 1], nseg - 1)],
                   OXZ[np.minimum(allp[:, 1], max(len(OXZ) - 1, 0))] if len(OXZ) else 0.0)
    t_, u_, ok = seg_hits(PXZ[:, :-1, None, :], PXZ[:, 1:, None, :], QXZ[:, None, :-1, :], QXZ[:, None, 1:, :])
    ok &= (t_ >= 0.0) & (t_ <= 1.0)
    hp, hi, hj = np.nonzero(ok)          # in pair order, then along each piece
    ht, hu = t_[hp, hi, hj], u_[hp, hi, hj]
    # lines meeting at a shallow angle run alongside each other rather than cross: separating
    # them is separate.py's job, and lifting one over the other there only makes a mess
    dp = PXZ[hp, hi + 1] - PXZ[hp, hi]
    dq = QXZ[hp, hj + 1] - QXZ[hp, hj]
    cosang = np.abs((dp * dq).sum(-1)) / np.maximum(np.linalg.norm(dp, axis=-1) * np.linalg.norm(dq, axis=-1), 1e-9)
    keep = cosang < math.cos(math.radians(MIN_CROSS_ANGLE))
    # but where OpenStreetMap puts one of two lines in this file on a higher layer, they really
    # do pass over each other, however shallow the angle, down to LAYER_CROSS_ANGLE. SH1
    # southbound flies over SH2 at Ngauranga at 18 degrees; left out, its bridge sat 5.8 m over
    # SH2 once the 9% grade brought SH1 down the gorge on the ground.
    seg_layer = np.array([sg["layer"] for sg in segments] + [0])
    seg_tun = np.array([sg["tunnel"] for sg in segments] + [False])
    same = what[hp] == 1
    a_, b_ = allp[hp, 0], np.where(same, np.minimum(allp[hp, 1], nseg), nseg)
    layered = same & (seg_layer[a_] != seg_layer[b_]) & ~seg_tun[a_] & ~seg_tun[b_]
    keep |= layered & (cosang < math.cos(math.radians(LAYER_CROSS_ANGLE)))
    hp, hi, hj, ht, hu = hp[keep], hi[keep], hj[keep], ht[keep], hu[keep]
    hwhat, hseg, hoth = what[hp], allp[hp, 0], allp[hp, 1]
    # the ground where each crossing is, for holding a ground line under another file's bridge
    HXZ = PXZ[hp, hi] + ht[:, None] * (PXZ[hp, hi + 1] - PXZ[hp, hi])
    HG = ground(HXZ[:, 0], HXZ[:, 1]) if len(HXZ) else np.zeros(0)

    # the clearance each crossing needs, with this file's piece over the other one (column 0)
    # and the other way round (column 1), from crossing_clearance; another file's piece counts
    # when its build carries its way (Line3D.way)
    HCLR = np.full((len(hseg), 2), CLEARANCE)
    for h in range(len(hseg)):
        sj = segments[hseg[h]]
        if hwhat[h] == 1:
            sk = segments[hoth[h]]
            wk = ways[sk["wi"]] if "wi" in sk else None
        else:
            sk = others3d[hoth[h]]
            wk = getattr(sk, "way", None)
            sk = {"sa": getattr(sk, "sa", 0.0), "sb": getattr(sk, "sb", 0.0)}
        if "wi" not in sj or wk is None:
            continue
        aj = sj["sa"] + (hi[h] + ht[h]) / 8 * (sj["sb"] - sj["sa"])
        ak = sk["sa"] + (hj[h] + hu[h]) / 8 * (sk["sb"] - sk["sa"])
        wj = ways[sj["wi"]]
        HCLR[h, 0] = crossing_clearance(wj, aj, wk, ak, kinds)[0]
        HCLR[h, 1] = crossing_clearance(wk, ak, wj, aj, kinds)[0]

    # settle the heights, then check every crossing in 3D: where the line going over is too
    # close to the one under it, hold the bridge up (or the tunnel down) and settle again
    decided, tries = {}, defaultdict(int)

    def path_len(a_nodes, b_nodes, limit):
        """Shortest distance along the network from either end of one piece to either end of
        another, or limit if it is at least that far."""
        best = {n_: 0.0 for n_ in a_nodes}
        heap_ = [(0.0, n_) for n_ in a_nodes]
        while heap_:
            d, n_ = heapq.heappop(heap_)
            if n_ in b_nodes:
                return d
            if d > best.get(n_, math.inf) or d >= limit:
                continue
            for k in node_segs[n_]:
                m_ = seg_b[k] if seg_a[k] == n_ else seg_a[k]
                nd_ = d + seglen(segments[k])
                if nd_ < best.get(m_, math.inf):
                    best[m_] = nd_; heapq.heappush(heap_, (nd_, m_))
        return limit

    t17 = np.linspace(0, 1, 17)
    sm17 = 3 * t17 ** 2 - 2 * t17 ** 3          # the game eases a piece's height out of each node

    def band_reach(src, band, y, extra=0.0):
        """Where the levelling band of a piece in `band` reaches the centre line of a piece in
        `src` (both lists of piece indices): (src piece, its point 0..16, band piece, that
        piece's road height beside the point). A ground piece levels the land to its road out to
        its half width plus 5.66 m on a city's fine ground (LEVEL_BAND adds a metre for the 4 m
        grid); the fade beyond only moves an average, which any level reaching the point beats.
        The band ends square at the piece's ends, where its nodes' own shaping takes over, so
        those don't count, nor do pieces that share a node."""
        from scipy.spatial import cKDTree
        src, band = np.asarray(src, int), np.asarray(band, int)
        empty = (np.zeros(0, int), np.zeros(0, int), np.zeros(0, int), np.zeros(0))
        if not len(src) or not len(band):
            return empty
        tt = t17[None, :, None]
        X17 = (1 - tt) ** 2 * Axz + 2 * (1 - tt) * tt * Cxz + tt ** 2 * Bxz
        Y17 = prof.heights(y, 17)
        hw = np.array([hw_of(sg["kind"]) for sg in segments])
        sp = X17[src].reshape(-1, 2)
        s_own = np.repeat(src, 17); s_t = np.tile(np.arange(17), len(src))
        bp = X17[band].reshape(-1, 2)
        b_own = np.repeat(band, 17)
        # candidate pairs: a band piece's sample within its reach plus half its sample spacing
        step = np.hypot(*np.diff(X17, axis=1).transpose(2, 0, 1)).max(1)
        r = float((hw[band] + LEVEL_BAND + extra + step[band]).max())
        hits = cKDTree(bp).query_ball_point(sp, r)
        pi = np.repeat(np.arange(len(sp)), [len(h) for h in hits])
        if not len(pi):
            return empty
        qi = np.concatenate([np.asarray(h, int) for h in hits])
        j, k = s_own[pi], b_own[qi]
        pk = np.unique(np.stack([pi, k], 1), axis=0)          # one row per (src point, band piece)
        pi, k = pk[:, 0], pk[:, 1]
        j = s_own[pi]
        keep = (j != k) & ~((seg_a[j] == seg_a[k]) | (seg_a[j] == seg_b[k]) | (seg_b[j] == seg_a[k]) | (seg_b[j] == seg_b[k]))
        pi, k, j = pi[keep], k[keep], j[keep]
        # nearest point on the band piece's centre line (16 straight pieces) and its height there
        P = sp[pi][:, None, :]
        A0, A1 = X17[k][:, :-1], X17[k][:, 1:]
        d = A1 - A0
        u = np.clip(((P - A0) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-9), 0, 1)
        dist = np.hypot(*(A0 + u[..., None] * d - P).transpose(2, 0, 1))
        m = dist.argmin(1)
        ii = np.arange(len(m))
        tk = (m + u[ii, m]) / 16
        yk = Y17[k, m] + (Y17[k, m + 1] - Y17[k, m]) * u[ii, m]
        keep = (dist[ii, m] < hw[k] + LEVEL_BAND + extra) & (tk > 1 / 16) & (tk < 15 / 16)
        return j[keep], s_t[pi][keep], k[keep], yk[keep]

    def band_floor(src, band, y):
        """The lowest band level reaching each point of each piece (pieces x 17; inf where none)."""
        lo = np.full((len(segments), 17), np.inf)
        j, t, k, yk = band_reach(src, band, y)
        np.minimum.at(lo, (j, t), yk)
        return lo

    def other_floor(src, y):
        """band_floor for the other file's ground pieces (others3d): the lowest level their bands
        give each point of each piece in src (pieces x 17; inf where none). The game levels both
        files' bands alike, so a track on its real embankment beside SH1 at Kaiwharawhara, or a
        ramp beside the Melling line, floats over the other file's cut as it would over its own."""
        import check_net as cn
        from scipy.spatial import cKDTree
        lo = np.full((len(segments), 17), np.inf)
        oth = [k for k, o in enumerate(others3d)
               if getattr(o, "prefab", None) and cn.kind_of(o.prefab) == "ground" and len(o) >= 2]
        src = np.asarray(src, int)
        if not oth or not len(src):
            return lo
        tt = t17[None, :, None]
        X17 = (1 - tt) ** 2 * Axz + 2 * (1 - tt) * tt * Cxz + tt ** 2 * Bxz
        sp = X17[src].reshape(-1, 2)
        s_own = np.repeat(src, 17); s_t = np.tile(np.arange(17), len(src))
        OP = np.array([[(p[0], p[2]) for p in others3d[k]] for k in oth], float)    # (pieces, 9, 2)
        OH = np.array([[p[1] for p in others3d[k]] for k in oth], float)
        ohw = np.array([cn.HALF_WIDTH.get(cn.base_name(others3d[k].prefab), 8.0) for k in oth])
        step = np.hypot(*np.diff(OP, axis=1).transpose(2, 0, 1)).max(1)
        hits = cKDTree(OP.reshape(-1, 2)).query_ball_point(sp, float((ohw + LEVEL_BAND + step).max()))
        pi = np.repeat(np.arange(len(sp)), [len(h) for h in hits])
        if not len(pi):
            return lo
        k = np.concatenate([np.asarray(h, int) for h in hits]) // OP.shape[1]
        pk = np.unique(np.stack([pi, k], 1), axis=0)
        pi, k = pk[:, 0], pk[:, 1]
        P = sp[pi][:, None, :]
        A0, A1 = OP[k][:, :-1], OP[k][:, 1:]
        d = A1 - A0
        u = np.clip(((P - A0) * d).sum(-1) / np.maximum((d * d).sum(-1), 1e-9), 0, 1)
        dist = np.hypot(*(A0 + u[..., None] * d - P).transpose(2, 0, 1))
        m = dist.argmin(1)
        ii = np.arange(len(m))
        n8 = OP.shape[1] - 1
        tk = (m + u[ii, m]) / n8
        yk = OH[k, m] + (OH[k, m + 1] - OH[k, m]) * u[ii, m]
        # the band ends square at the piece's ends, as in band_reach
        keep = (dist[ii, m] < ohw[k] + LEVEL_BAND) & (tk > 1 / 16) & (tk < 15 / 16)
        np.minimum.at(lo, (s_own[pi][keep], s_t[pi][keep]), yk[keep])
        return lo

    for rnd in range(14):
        y = settle()
        Y = prof.heights(y, 9)
        PY = Y[hseg]
        QY = np.where(hwhat[:, None] == 1, Y[np.minimum(hoth, nseg - 1)],
                      OY[np.minimum(hoth, max(len(OY) - 1, 0))] if len(OY) else 0.0)
        r = np.arange(len(hp))
        YJ = PY[r, hi] + ht * (PY[r, hi + 1] - PY[r, hi])
        YK = QY[r, hj] + hu * (QY[r, hj + 1] - QY[r, hj])
        fixes = 0
        for h in np.nonzero(np.abs(YJ - YK) < np.where(YJ >= YK, HCLR[:, 0], HCLR[:, 1]) - 0.5)[0].tolist():
            j, k = int(hseg[h]), int(hoth[h])
            yj, yk = YJ[h], YK[h]
            sj = segments[j]
            sk = segments[k] if hwhat[h] == 1 else None
            # which goes over: the line already higher, decided once per crossing so it
            # cannot flip between rounds. Across files only this file's line moves.
            if sk is None:
                # A line on the ground (layer 0, no bridge) stays under the other file's bridge
                # or layer 1 line, as OpenStreetMap has it, where it can do so without digging
                # in more than UNDER_DIG. Going by height alone sent SH1 over the railway bridge
                # at Ngauranga, which really carries the NIMT over all four SH1 carriageways.
                level = sj["layer"] == 0 and sj["drawn_level"]
                c_over, c_under = HCLR[h, 0], HCLR[h, 1]
                under_ok = level and OUP[k] and yk - c_under >= HG[h] - UNDER_DIG
                if sj["role"] == "slope":
                    continue        # a portal's slope keeps its depths
                elif sj["tunnel"] and yj < yk:
                    moves = [(sj, yk - CLEARANCE)]
                elif under_ok:
                    if yk - yj >= c_under - 0.5:
                        continue
                    moves = [(sj, yk - c_under)]
                elif yj >= yk - 1.0:
                    # A bridge here goes over only a line that is below it or about level.
                    # One already well below the other line is left alone: lifting it towards
                    # a deck above it only brought it to 4 m under SH1 at Ngauranga, a clash.
                    if yj - yk >= c_over - 0.5:
                        continue
                    moves = [(sj, yk + c_over)]
                else:
                    continue
            else:
                pair = (j, k)
                # Two pieces joined only a short way apart can't pass over each other: lifting
                # one drags the other up with it, round after round. A crossing like that is a
                # tangle in the drawing, not an overpass, so leave it; so is one still short
                # after three lifts.
                # two streets drawn on the ground cross on the ground: separate.py has made
                # most such crossings intersections, and what is left are bends of curves
                # brushing past each other, not overpasses
                if (pair not in decided and sj["drawn_level"] and sk["drawn_level"]
                        and min(kinds[sj["kind"]]["grade"], kinds[sk["kind"]]["grade"]) > STREET_GRADE):
                    decided[pair] = None
                if pair not in decided:
                    steep_ = max(kinds[sj["kind"]]["grade"], kinds[sk["kind"]]["grade"])
                    need = 1.5 * CLEARANCE / steep_
                    if path_len({sj["a"], sj["b"]}, {sk["a"], sk["b"]}, need) < need:
                        decided[pair] = None
                if decided.get(pair, 0) is None or tries[pair] >= 3:
                    continue
                tries[pair] += 1
                if pair not in decided:
                    # OpenStreetMap's layers come first where they differ, then the line already
                    # higher. By height alone the Johnsonville southbound on-ramp went over the
                    # Newlands Road bridges (layer 1) once the 9% grade let it start higher.
                    if sj["tunnel"] or sk["tunnel"]:
                        decided[pair] = (-sj["tunnel"], -sk["tunnel"])
                    elif sj["layer"] != sk["layer"]:
                        decided[pair] = (sj["layer"], sk["layer"])
                    else:
                        decided[pair] = (yj, yk)
                j_over = decided[pair][0] >= decided[pair][1]
                top, bot = (sj, sk) if j_over else (sk, sj)
                ytop, ybot = (yj, yk) if j_over else (yk, yj)
                short = HCLR[h, 0 if j_over else 1] - (ytop - ybot)
                if short <= 0:
                    continue        # clear by the real clearance this crossing takes
                if top["role"] == "slope":
                    continue        # a portal's slope keeps its depths
                if bot["role"] == "slope":
                    # a street over a portal's cutting goes over it on a bridge, as the real
                    # ones over the Terrace Tunnel's approaches do, and the slope keeps its depths
                    moves = [(top, ytop + short + 0.3)]
                elif bot["tunnel"]:
                    moves = [(bot, ybot - short)]
                elif not bot["bridge"] and kinds[bot["kind"]]["grade"] >= FOLLOW_GRADE:
                    moves = [(top, ytop + short + 0.3)]     # a street on the ground stays there
                else:
                    # the line over rises by most of what is missing, the one under drops a little
                    moves = [(top, ytop + 0.7 * short + 0.3), (bot, ybot - 0.3 * short - 0.3)]
            # NET_CROSS_AT="x,z" lists each crossing fix within 120 m of the point (a diagnostic)
            if os.environ.get("NET_CROSS_AT"):
                qx, qz = (float(c_) for c_ in os.environ["NET_CROSS_AT"].split(","))
                if math.hypot(HXZ[h, 0] - qx, HXZ[h, 1] - qz) < 120:
                    print(f"    CROSS rnd {rnd} at ({HXZ[h, 0]:.0f},{HXZ[h, 1]:.0f}) {sj['kind']} y {yj:.1f} vs "
                          f"{(sk or {}).get('kind', 'other file')} y {yk:.1f}: moves "
                          + ", ".join(f"{s_['kind']} ({nodes[s_['a']]['x']:.0f},{nodes[s_['a']]['z']:.0f})-"
                                      f"({nodes[s_['b']]['x']:.0f},{nodes[s_['b']]['z']:.0f}) to {w_:.1f}" for s_, w_ in moves))
            for sg, want in moves:
                # a move that lowers the line at the crossing never raises either end: the
                # line's height there is between its ends', so an end can already be under
                # the height wanted at the crossing, and lifting it to that height dragged
                # the junction under SH1 at Aotea Quay up a metre a round
                # And a move that lifts it never lowers either end: the end of the Ngauranga
                # flyover, 2 m over the ground on its real abutment, was held at the height
                # wanted over SH1 80 m away, 2.4 m under the ground (-426, 2630)
                down = want < (yj if sg is sj else yk)
                for n_ in (sg["a"], sg["b"]):
                    if (down and want >= y[n_]) or (not down and want <= y[n_]):
                        continue
                    up = want > y[n_]
                    tgt[n_] = max(tgt[n_], want) if up else min(tgt[n_], want)
                    wt[n_] = max(wt[n_], 40.0); pinned[n_] = True
                    if up and want > nodes[n_]["g"] + ELEVATED_ABOVE:
                        nodes[n_]["bridge"] = True
                if want > (y[sg["a"]] + y[sg["b"]]) / 2:
                    sg["bridge"] = True
                fixes += 1
        if not fixes:
            break
    else:
        y = settle()
    print(f"  crossings checked in 3D: {rnd + 1} round(s), {int(pinned.sum())} nodes held for clearance")
    # NET_NODE_AT="x,z;x,z" lists each node within 200 m of each point with its target, weight,
    # settled height, ground and real surface (a diagnostic)
    _dbg = [tuple(float(c_) for c_ in q.split(",")) for q in os.environ.get("NET_NODE_AT", "").split(";") if q]
    for i, n_ in enumerate(nodes):
        if _dbg and min(math.hypot(n_["x"] - qx, n_["z"] - qz) for qx, qz, *_ in _dbg) < 200:
            print(f"    NODE ({n_['x']:.0f},{n_['z']:.0f}) {'/'.join(sorted(n_['kinds']))} target {tgt[i]:.1f} w {wt[i]:g} "
                  f"y {y[i]:.1f} g {n_['g']:.1f} real {n_['real']:.1f} pinned {bool(pinned[i])} hold {bool(n_.get('hold'))}"
                  + (f" before the wall ties {y_free[i]:.1f}, kept within {wall_box[0][i]:.1f} to {wall_box[1][i]:.1f}"
                     f"{' (tied)' if i in set(ties_[0].tolist()) else ''}" if wall_box else ""))
    for i, n_ in enumerate(nodes):
        n_["y"] = float(y[i])
        n_["pin"] = bool(pinned[i])      # held for a crossing's clearance (ease_corners_late leaves it)
        n_["elevated"] = n_["bridge"] and n_["y"] - n_["g"] > ELEVATED_ABOVE
        n_["underground"] = n_["tunnel"] and n_["y"] < n_["g"] - UNDER_BELOW
    # at a planned portal the parts decide: every node of a tunnel piece and the deep end of a
    # slope are underground, the slope's open end is not
    for sg in segments:
        if sg["role"] == "tunnel":
            nodes[sg["a"]]["underground"] = nodes[sg["b"]]["underground"] = True
    for sg in segments:
        if sg["role"] == "slope":
            deep, open_ = (sg["b"], sg["a"]) if sg["deep_is_b"] else (sg["a"], sg["b"])
            nodes[deep]["underground"] = True
            nodes[open_]["underground"] = False

    # choose each piece now that heights are settled
    for sg in segments:
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        k_ = kinds[sg["kind"]]
        if sg["role"] == "slope":
            sg["prefab"] = k_["slope"]
        elif sg["role"] == "tunnel":
            sg["prefab"] = k_["tunnel"]
        elif sg["tunnel"] and A["underground"] and B["underground"]:
            sg["prefab"] = k_["tunnel"]
        elif sg["tunnel"] and (A["underground"] or B["underground"]):
            sg["prefab"] = k_["slope"]
        elif sg["bridge"] and (A["elevated"] or B["elevated"]):
            sg["prefab"] = k_["elevated"]
        elif (not sg["tunnel"] and max(A["y"] - A["g"], B["y"] - B["g"]) > HANGING
              and min(A["y"] - A["g"], B["y"] - B["g"]) > -1.0
              # a motorway really on the ground at both ends is on a real embankment the
              # heightmap lacks: up to EMBANKED the ground piece builds it, where the elevated
              # one stood with its other end a deck on the ground (7642, 7763)
              and not (REAL_WEIGHT > 0 and TIE_KIND_GRADE < k_["grade"] <= FOLLOW_GRADE
                       and not math.isnan(A["real"]) and not math.isnan(B["real"])
                       and max(A["y"] - A["g"], B["y"] - B["g"]) <= EMBANKED)):
            # a piece left hanging in the air (coming down off a bridge, or where a ramp meets a
            # viaduct) on the ground piece would pull an embankment up under it
            sg["prefab"] = k_["elevated"]
        else:
            sg["prefab"] = k_["ground"]
    # A bridge laid as one piece from abutment to abutment has neither node over the gap it
    # spans, so both its nodes are on the ground and it was built as a ground piece: an 8 m bank
    # across the stream under the Westchester Drive bridge (-700, 7571). Where the land under
    # such a piece is SPAN_OVER below it at SPAN_POINTS of its 15 inner points it is the
    # deck it is on the map.
    spans = []
    prof = game_profile(nodes, segments, kinds)       # now with the pieces chosen
    Ysp = prof.heights([n_["y"] for n_ in nodes], 17)
    for j, sg in enumerate(segments):
        if not sg["bridge"] or sg["role"] or sg["tunnel"] or sg["rbt"] or sg["prefab"] != kinds[sg["kind"]]["ground"]:
            continue
        tt_ = t17[:, None]
        X_ = (1 - tt_) ** 2 * Axz[j] + 2 * (1 - tt_) * tt_ * Cxz[j] + tt_ ** 2 * Bxz[j]
        ya_, yb_ = nodes[sg["a"]]["y"], nodes[sg["b"]]["y"]
        over = Ysp[j] - ground(X_[:, 0], X_[:, 1])
        if int((over[1:16] > SPAN_OVER).sum()) >= SPAN_POINTS:
            sg["prefab"] = kinds[sg["kind"]]["elevated"]
            spans.append(f"({X_[8][0]:.0f},{X_[8][1]:.0f}) {float(over[1:16].max()):.1f} m")
    if spans:
        print(f"  {len(spans)} bridge(s) in one piece with both ends on the ground built as decks over the gap they span: "
              + ", ".join(spans[:12]) + (" ..." if len(spans) > 12 else ""))
    # A ground piece well above another whose band reaches its centre line floats over the cut
    # the game makes there (where two bands meet the lower level wins). The elevated piece only
    # caps the land under it, 1.5 m under its deck, so it stands over the lower level on its
    # pillars instead of floating. A piece is made elevated only where that is clearly better:
    #   - it would really float: over LEVEL_ELEVATE m above the lowest band reaching its centre
    #     line, at LEVEL_POINTS or more of its 15 inner points (every 1/16);
    #   - the deck stands clear of the ground: at no more than LEVEL_LOW of its inner points is
    #     it under LEVEL_CLEAR m above the land and that band, where the game would dig a trench
    #     under a deck at ground level; and nowhere is it more than LEVEL_ON_LAND under the land
    #     (half buried, check_net's "elevated" fault);
    #   - it is not a city street (those zone, and stay on the ground, as at crossings);
    #   - no ground piece beside it, left on the ground, would end up more than 0.5 m lower under
    #     the deck's cap than under its level (the cap is 1.5 m under the road);
    #   - it is not a stub under LEVEL_STUB m long with only ground pieces at both ends.
    if LEVEL_ELEVATE:
        yv = np.array([n_["y"] for n_ in nodes])
        gl = [j for j, sg in enumerate(segments) if sg["prefab"] == kinds[sg["kind"]]["ground"] and not sg["role"]]
        tt = t17[None, :, None]
        X17 = (1 - tt) ** 2 * Axz + 2 * (1 - tt) * tt * Cxz + tt ** 2 * Bxz
        prof = game_profile(nodes, segments, kinds)   # with the bridges in one piece made decks
        Y17 = prof.heights(yv, 17)
        plen = np.hypot(*np.diff(X17, axis=1).transpose(2, 0, 1)).sum(1)
        at_node = {}
        for j, sg in enumerate(segments):
            at_node.setdefault(sg["a"], []).append(j); at_node.setdefault(sg["b"], []).append(j)
        elevated_now = {j for j, sg in enumerate(segments) if sg["prefab"] == kinds[sg["kind"]]["elevated"]}
        cand = [j for j in gl if kinds[segments[j]["kind"]]["grade"] <= FOLLOW_GRADE]
        floor = np.minimum(band_floor(cand, gl, yv), other_floor(cand, yv))
        inner = slice(1, 16)
        why = dict(float=0, clear=0, land=0, harm=0, stub=0)
        keep = []
        for j in cand:
            fl = (Y17[j] - floor[j])[inner]
            if (fl > LEVEL_ELEVATE).sum() < LEVEL_POINTS:
                continue
            why["float"] += 1
            land = ground(X17[j][:, 0], X17[j][:, 1])
            if (Y17[j] - land).min() < LEVEL_ON_LAND:
                why["land"] += 1
                continue
            clear = (Y17[j] - np.minimum(land, floor[j]))[inner]
            if (clear < LEVEL_CLEAR).sum() > LEVEL_LOW:
                why["clear"] += 1
                continue
            keep.append(j)
        lifted = set(keep)
        for _ in range(10):
            drop = set()
            # pieces left on the ground that sit in a lifted piece's band and would sink under its cap
            rest = [j for j in gl if j not in lifted]
            hj, ht, hk, hy = band_reach(rest, sorted(lifted), yv)
            for k in np.unique(hk[Y17[hj, ht] > hy - 1.0]).tolist():
                drop.add(k); why["harm"] += 1
            for j in lifted - drop:
                # track cuts 12 m back at each node where its piece changes (m_minCornerOffset):
                # a lifted track piece shorter than LEVEL_STUB_RAIL is eaten by its own ends
                # (-3949, 2238), whatever its neighbours
                if kinds[segments[j]["kind"]]["grade"] <= TIE_KIND_GRADE and plen[j] < LEVEL_STUB_RAIL:
                    drop.add(j); why["stub"] += 1
                    continue
                if plen[j] < LEVEL_STUB and not any(
                        o != j and (o in lifted or o in elevated_now) for n_ in (seg_a[j], seg_b[j]) for o in at_node[n_]):
                    drop.add(j); why["stub"] += 1
            if not drop:
                break
            lifted -= drop
        for j in lifted:
            segments[j]["prefab"] = kinds[segments[j]["kind"]]["elevated"]
        print(f"  {len(lifted)} ground piece(s) floating over {LEVEL_ELEVATE:g} m above a band beside them made "
              f"elevated ({why['float']} floating; left on the ground: {why['land']} under their land, "
              f"{why['clear']} too low for a deck, {why['harm']} would sink a piece beside, {why['stub']} short stubs)")
    def split_piece(j, t):
        """Segment j cut in two at t along its curve, with a new node there: j keeps the first
        part and the second is added to the end of segments. Returns the second's index."""
        sg = segments[j]
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        a, b, c = np.array([A["x"], A["z"]]), np.array([B["x"], B["z"]]), np.asarray(sg["ctrl"], float)
        ac, cb = a + t * (c - a), c + t * (b - c)
        m = ac + t * (cb - ac)
        dm = cb - ac
        dm = dm / max(float(np.hypot(*dm)), 1e-9)
        # the height in proportion to the length along the curve, so both parts climb at the
        # piece's own grade
        tq = np.linspace(0, 1, 65)[:, None]
        q = (1 - tq) ** 2 * a + 2 * (1 - tq) * tq * c + tq ** 2 * b
        arc_ = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(q, axis=0).T))])
        sm = float(np.interp(t, tq[:, 0], arc_) / max(arc_[-1], 1e-9))
        x, z = float(m[0]), float(m[1])
        nodes.append({"x": x, "z": z, "g": float(ground(x, z)[0]), "target": 0.0, "weight": 0.0,
                      "segs": [], "kinds": {sg["kind"]}, "bridge": sg["bridge"], "tunnel": False,
                      "y": float(A["y"] + (B["y"] - A["y"]) * sm), "elevated": False, "underground": False})
        nm = len(nodes) - 1
        second = dict(sg)
        second.update(a=nm, ctrl=cb, ta=dm, mid=(m + b) / 2)
        sg.update(b=nm, ctrl=ac, tb=-dm, mid=(a + m) / 2)
        segments.append(second)
        k2 = len(segments) - 1
        nodes[second["b"]]["segs"] = [k2 if o == j else o for o in nodes[second["b"]]["segs"]]
        nodes[nm]["segs"] = [j, k2]
        return k2

    # Where a bridge comes down to the ground inside the band a lower ground piece beside it levels,
    # the lower level wins at the landing and the game cuts a notch across the higher road: SH1
    # southbound south of Ngauranga lands 13 m from the Hutt Road link, 9 m below it. The ground
    # piece at such a landing is split where it leaves that band (LANDING_MARGIN on), and the part
    # inside it is elevated, so the bridge's end stands over the cut instead of lying in it. Only
    # where the elevated part is under LANDING_SHARE of the piece and at least MIN_SEG long.
    if LEVEL_ELEVATE:
        yv = np.array([n_["y"] for n_ in nodes])
        prof = game_profile(nodes, segments, kinds)   # with the lifted pieces
        Yl = prof.heights(yv, 17)
        is_el = lambda j: segments[j]["prefab"] == kinds[segments[j]["kind"]]["elevated"]
        gl = [j for j, sg in enumerate(segments) if sg["prefab"] == kinds[sg["kind"]]["ground"] and not sg["role"]]
        land = []
        for j in gl:
            sg = segments[j]
            for end in ("a", "b"):
                n_ = sg[end]
                others = [o for o in nodes[n_]["segs"] if o != j]
                if len(others) == 1 and is_el(others[0]) and segments[others[0]]["kind"] == sg["kind"]:
                    land.append((j, end))
        splits, where = [], []
        if land:
            # the band reaching any part of the piece's width, not only its centre line
            low = {}
            for hw_ in sorted({hw_of(segments[j]["kind"]) for j, _ in land}):
                src = sorted({j for j, _ in land if hw_of(segments[j]["kind"]) == hw_})
                hj, ht, hk, hy = band_reach(src, gl, yv, extra=hw_)
                for j_, t_, y_ in zip(hj.tolist(), ht.tolist(), hy.tolist()):
                    low[(j_, t_)] = min(low.get((j_, t_), np.inf), y_)
            for j, end in land:
                sg = segments[j]
                ya, yb = yv[sg["a"]], yv[sg["b"]]
                yy = Yl[j]
                order = range(17) if end == "a" else range(16, -1, -1)
                inside = []
                for t_ in order:
                    if yy[t_] - low.get((j, t_), np.inf) > LEVEL_ELEVATE:
                        inside.append(t_)
                    else:
                        break
                if not inside:
                    continue
                reach_t = len(inside) / 16 + LANDING_MARGIN / max(plen[j], 1e-6)
                L_el = reach_t * plen[j]
                if reach_t > LANDING_SHARE or L_el < MIN_SEG or plen[j] - L_el < 2 * MIN_SEG:
                    continue
                splits.append((j, end, reach_t if end == "a" else 1 - reach_t))
                where.append(f"({nodes[sg[end]]['x']:.0f}, {nodes[sg[end]]['z']:.0f})")
        for j, end, t in splits:
            k2 = split_piece(j, t)
            el = j if end == "a" else k2
            segments[el]["prefab"] = kinds[segments[el]["kind"]]["elevated"]
        if splits:
            print(f"  {len(splits)} bridge landing(s) inside a lower band beside them: the piece split and "
                  f"its first part elevated, at " + ", ".join(where))
    # A bridge's way is built on the ground wherever its heights come within ELEVATED_ABOVE of the
    # land: the last of a bridge's reach, or a bridge OpenStreetMap draws along a hillside. Where
    # such a piece of street stands beside a lower ground piece it isn't joined to, closer than
    # the band the game levels (the motorway cutting under the Boulcott Street bridge's landing,
    # 7 m down with their edges touching; the lane off The Terrace beside it, 9 m), the lower
    # level takes the ground from under it and the sky shows (wall_ties' wall, too high to tie,
    # and wallpush.py leaves bridges where they are). The real place has an abutment wall. The
    # piece is built as the deck it is on the map, which stands over the lower level instead of
    # on it. Only on the versions with local streets; the same test as check_net's wall.
    # The same is done for a street wallpush.py had to leave on its real line on a wall (its way
    # has "walled": Oak Park Avenue on the lip of the motorway cutting, 1.5 m from the motorway's
    # edge and 9 m above it, where the real street stands on a retaining wall). Left as a ground
    # piece its middle hangs 4 m over the ground the motorway levels; moved clear it would be
    # 7 m off its line, in the houses. As a deck it keeps its line and stands on the wall.
    streets_ = any(w.get("eased") for w in ways)
    # the main carriageways only: a ramp made a deck stood a pillar in SH1's lanes (3205,5140) and
    # left a short low deck at Thorndon (-3869,-719), true scale, in the 10 December gate
    motorway_ = lambda k_: (WALL_DECK_MOTORWAY and TIE_KIND_GRADE < kinds[k_]["grade"] <= FOLLOW_GRADE
                            and "Ramp" not in kinds[k_]["ground"])
    if WALL_DECK > 0 and (streets_ or WALL_DECK_MOTORWAY):
        from scipy.spatial import cKDTree
        is_gr = lambda sg: sg["prefab"] == kinds[sg["kind"]]["ground"] and not sg["role"] and not sg["tunnel"]
        is_el = lambda j: segments[j]["prefab"] == kinds[segments[j]["kind"]]["elevated"]
        G = [j for j, sg in enumerate(segments) if is_gr(sg)]
        t9_ = np.linspace(0, 1, 9)[None, :, None]
        a_ = np.array([[nodes[segments[j]["a"]]["x"], nodes[segments[j]["a"]]["z"]] for j in G]).reshape(-1, 1, 2)
        b_ = np.array([[nodes[segments[j]["b"]]["x"], nodes[segments[j]["b"]]["z"]] for j in G]).reshape(-1, 1, 2)
        c_ = np.array([segments[j]["ctrl"] for j in G], float).reshape(-1, 1, 2)
        Q = (1 - t9_) ** 2 * a_ + 2 * (1 - t9_) * t9_ * c_ + t9_ ** 2 * b_
        ya = np.array([nodes[segments[j]["a"]]["y"] for j in G]); yb = np.array([nodes[segments[j]["b"]]["y"] for j in G])
        hw = np.array([hw_of(segments[j]["kind"]) for j in G])
        plen = np.hypot(*np.diff(Q, axis=1).transpose(2, 0, 1)).sum(1)
        close = {}
        def close_nodes(j):
            if j not in close:
                close[j] = {e for n_ in (segments[j]["a"], segments[j]["b"]) for o in nodes[n_]["segs"]
                            for e in (segments[o]["a"], segments[o]["b"])}
            return close[j]
        decks, cuts = set(), []
        tree_ = cKDTree(Q.reshape(-1, 2))
        def on_wall(ku):
            """Ground piece G[ku] every 2 m or so, as the check has it: where it stands on a wall."""
            j = G[ku]
            su = segments[j]
            n_s = max(9, int(plen[ku] / 2.0) + 1)
            tu = np.linspace(0, 1, n_s)[:, None]
            Pu = (1 - tu) ** 2 * a_[ku] + 2 * (1 - tu) * tu * c_[ku] + tu ** 2 * b_[ku]
            near_u = tree_.query_ball_point(Pu, 2 * float(hw.max()) + WALL_GAP + 12.0)
            bad = np.zeros(n_s, bool)
            for s_ in range(n_s):
                p = Pu[s_]
                yu = ya[ku] + (yb[ku] - ya[ku]) * s_ / (n_s - 1)
                for k in {q // 9 for q in near_u[s_]}:
                    i = G[k]
                    sv = segments[i]
                    if k == ku or {su["a"], su["b"]} & {sv["a"], sv["b"]}:
                        continue
                    A0, A1 = Q[k, :-1], Q[k, 1:]
                    d = A1 - A0
                    f = np.clip(((p - A0) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
                    dist = np.hypot(*(A0 + f[:, None] * d - p).T)
                    m = int(dist.argmin())
                    if float(dist[m]) - hw[ku] - hw[k] >= WALL_GAP:
                        continue
                    if yu - (ya[k] + (yb[k] - ya[k]) * (m + float(f[m])) / 8) <= WALL_DECK:
                        continue
                    if any(math.hypot(nodes[e]["x"] - p[0], nodes[e]["z"] - p[1]) < WALL_NODE + hw[ku]
                           for e in close_nodes(j) & close_nodes(i)):
                        continue
                    bad[s_] = True
                    break
            return bad
        def _in_lanes(p, y, ku):
            """Whether a pillar at p (x, z), height y, of piece G[ku] lands in the lanes of a
            ground piece over 2 m below it that it doesn't share a node with."""
            su = segments[G[ku]]
            for q in tree_.query_ball_point(p, float(hw.max()) + 1.0):
                k = q // 9
                sv = segments[G[k]]
                if k == ku or {su["a"], su["b"]} & {sv["a"], sv["b"]}:
                    continue
                A0, A1 = Q[k, :-1], Q[k, 1:]
                d = A1 - A0
                f = np.clip(((p - A0) * d).sum(1) / np.maximum((d * d).sum(1), 1e-9), 0, 1)
                dist = np.hypot(*(A0 + f[:, None] * d - p).T)
                m = int(dist.argmin())
                if dist[m] < hw[k] and y - (ya[k] + (yb[k] - ya[k]) * (m + float(f[m])) / 8) > 2.0:
                    return True
            return False
        for ku, j in enumerate(G):
            su = segments[j]
            street_deck = (streets_ and (su["bridge"] or su.get("walled")) and kinds[su["kind"]]["grade"] > STREET_GRADE)
            if su["rbt"] or not (street_deck or motorway_(su["kind"])):
                continue
            bad = on_wall(ku)
            n_s = len(bad)
            run = best = end_ = 0
            for i_, v_ in enumerate(bad):
                run = run + 1 if v_ else 0
                if run > best:
                    best, end_ = run, i_
            step_ = plen[ku] / (n_s - 1)
            if best < 2 or (best - 1) * step_ < WALL_DECK_LEN - 1e-6:
                continue
            # a long piece on the wall only at one end is cut where it leaves it (LANDING_MARGIN
            # on), and only that part is a deck: the rest lies on its own land
            first_ = end_ - best + 1
            part = None
            if first_ <= 1 and (end_ * step_ + LANDING_MARGIN) <= LANDING_SHARE * plen[ku]:
                part = ("a", (end_ * step_ + LANDING_MARGIN) / plen[ku])
            elif end_ >= n_s - 2 and ((n_s - 1 - first_) * step_ + LANDING_MARGIN) <= LANDING_SHARE * plen[ku]:
                part = ("b", 1 - ((n_s - 1 - first_) * step_ + LANDING_MARGIN) / plen[ku])
            if not street_deck:
                # a motorway's deck stands pillars at its nodes: not where one would land in the
                # lanes of a ground piece over 2 m below (a ramp 3 m over SH1 at 3205,5140, true
                # scale, put one 8.7 m from SH1's middle)
                if part:
                    t_ = part[1]
                    stands = [((1 - t_) ** 2 * a_[ku, 0] + 2 * (1 - t_) * t_ * c_[ku, 0] + t_ ** 2 * b_[ku, 0]),
                              (a_[ku, 0] if part[0] == "a" else b_[ku, 0])]
                    ys_ = [ya[ku] + (yb[ku] - ya[ku]) * t_, ya[ku] if part[0] == "a" else yb[ku]]
                else:
                    stands, ys_ = [a_[ku, 0], b_[ku, 0]], [ya[ku], yb[ku]]
                if any(_in_lanes(p_, y_, ku) for p_, y_ in zip(stands, ys_)):
                    continue
            if part and min(part[1], 1 - part[1]) * plen[ku] >= MIN_SEG:
                cuts.append((j, part[0], part[1]))
            else:
                decks.add(j)
        # The street a deck lands on, where it is still on the wall (The Terrace south of its
        # bridge over Boulcott Street): cut where it leaves the wall, as a bridge's landing is
        # above, and the part on the wall is deck too
        k_of = {j: ku for ku, j in enumerate(G)}
        for j in sorted(decks):
            for e_ in ("a", "b"):
                n_ = segments[j][e_]
                o = [o for o in nodes[n_]["segs"] if o != j]
                if len(o) != 1 or o[0] not in k_of or o[0] in decks or any(q_[0] == o[0] for q_ in cuts):
                    continue
                o = o[0]
                so, ko = segments[o], k_of[o]
                if so["kind"] != segments[j]["kind"] or so["rbt"]:
                    continue
                bad = on_wall(ko)
                end = "a" if so["a"] == n_ else "b"
                run = 0
                for v_ in (bad if end == "a" else bad[::-1]):
                    if not v_:
                        break
                    run += 1
                if run < 2:
                    continue
                reach = ((run - 1) * plen[ko] / (len(bad) - 1) + LANDING_MARGIN) / plen[ko]
                if reach > LANDING_SHARE or min(reach, 1 - reach) * plen[ko] < MIN_SEG:
                    continue
                cuts.append((o, end, reach if end == "a" else 1 - reach))
        for j, end, t in cuts:
            k2 = split_piece(j, t)
            decks.add(j if end == "a" else k2)
        # a deck under LEVEL_STUB long between two ground pieces is eaten by its own ends
        gl_len = {j: seglen(segments[j]) for j in decks}
        for _ in range(10):
            drop = {j for j in decks if gl_len[j] < LEVEL_STUB and not any(
                o != j and (o in decks or is_el(o)) for n_ in (segments[j]["a"], segments[j]["b"]) for o in nodes[n_]["segs"])}
            if not drop:
                break
            decks -= drop
        for j in decks:
            segments[j]["prefab"] = kinds[segments[j]["kind"]]["elevated"]
        if decks:
            print(f"  {len(decks)} piece(s) of street on a bridge's way or a retaining wall, left on the ground over {WALL_DECK:g} m above a piece "
                  f"beside them, built as decks: " + ", ".join(
                      f"({(nodes[segments[j]['a']]['x'] + nodes[segments[j]['b']]['x']) / 2:.0f}, "
                      f"{(nodes[segments[j]['a']]['z'] + nodes[segments[j]['b']]['z']) / 2:.0f})" for j in sorted(decks)))
    # a short piece between a junction and a change of version takes the version beyond (shortfix.py)
    if os.environ.get("NET_SNAPSHOT") and write:
        # NET_SNAPSHOT=folder keeps the nodes and segments as they stand before the late junction
        # fixes, to try shortfix.py's late passes on without a whole build (a diagnostic)
        import pickle
        with open(os.path.join(os.environ["NET_SNAPSHOT"], os.path.basename(out) + ".late.pkl"), "wb") as fh_:
            pickle.dump({"nodes": nodes, "segments": segments, "kinds": kinds, "hanging": HANGING}, fh_)
    _sf.pinch_trace(nodes, segments, kinds, "pre-late")
    if os.environ.get("NET_SHORTFIX", "1") != "0":
        import shortfix
        shortfix.unify_versions(nodes, segments, kinds, HANGING, ground=ground)
        stubs = shortfix.join_stubs(nodes, segments, kinds)
        late = shortfix.relay_late(nodes, segments, kinds, ground=ground) if os.environ.get("NET_RELAY", "1") != "0" else []
        if stubs or late:
            keep_seg = [j for j, sg in enumerate(segments) if sg is not None]
            seg_new = {j: i for i, j in enumerate(keep_seg)}
            keep_node = [i for i, n_ in enumerate(nodes) if n_["segs"]]
            node_new = {i: k2 for k2, i in enumerate(keep_node)}
            segments = [segments[j] for j in keep_seg]
            for sg in segments:
                sg["a"], sg["b"] = node_new[sg["a"]], node_new[sg["b"]]
            nodes = [nodes[i] for i in keep_node]
            for n_ in nodes:
                n_["segs"] = [seg_new[j] for j in n_["segs"]]
    _sf.pinch_trace(nodes, segments, kinds, "post-late")
    if any(w.get("eased") for w in ways) and os.environ.get("NET_CORNER_LATE", "1") != "0":
        ease_corners_late(nodes, segments, kinds, priority)
    # pillars of elevated pieces slide along their lines, clear of the roads and tracks under them
    import pillars
    pillars.clear(nodes, segments, kinds, ground, others3d)
    _sf.pinch_trace(nodes, segments, kinds, "post-pillars")
    # The game levels the land along a slope from its start node (12 m over the road) to its end
    # node (the road), so the start node must be the deep end. Where it isn't, the segment is
    # stored the other way round with the Invert flag flipped: the same road, the same lanes and
    # the same direction of traffic (Invert is how the game keeps left; checked in the game on
    # 5 December 2026), with the deep end first. The flag does nothing to the ground.
    for sg in segments:
        sg["invert"] = True
        if sg["role"] == "slope" and sg["deep_is_b"]:
            sg["a"], sg["b"] = sg["b"], sg["a"]
            sg["ta"], sg["tb"] = sg["tb"], sg["ta"]
            sg["deep_is_b"] = False
            sg["invert"] = False

    busy =[i for i, n_ in enumerate(nodes) if len(n_["segs"]) > 8]
    assert not busy, f"nodes with more than 8 segments: {busy[:5]}"
    assert len(nodes) < 32768 and len(segments) < 36864, "more nodes or segments than the game allows"
    lengths = [seglen(sg) for sg in segments]

    pic = out.replace(".xml", " preview.png")
    if write:
        # write the Move It file
        f3 = lambda v: f"{v:.4f}".rstrip("0").rstrip(".") if v != 0 else "0"
        def vec(tag, x, y_, z, ind):
            return f"{ind}<{tag}>\n{ind}  <x>{f3(x)}</x>\n{ind}  <y>{f3(y_)}</y>\n{ind}  <z>{f3(z)}</z>\n{ind}</{tag}>\n"
        def unit(dx, dz):
            L_ = math.hypot(dx, dz) or 1.0
            return dx / L_, dz / L_
        cx = float(np.mean([n_["x"] for n_ in nodes])); cz = float(np.mean([n_["z"] for n_ in nodes]))
        cy = float(np.mean([n_["y"] for n_ in nodes]))
        parts = ['<?xml version="1.0" encoding="utf-8"?>\n',
                 '<Selection xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">\n',
                 vec("center", cx, cy, cz, "  "),
                 "  <version>2.10.0</version>\n  <includesPO>false</includesPO>\n",
                 f"  <terrainHeight>{f3(float(ground(cx, cz)[0]))}</terrainHeight>\n"]
        for i, n_ in enumerate(nodes, start=1):
            kind = next(k2 for k2 in priority if k2 in n_["kinds"])
            k_ = kinds[kind]
            prefab = k_["tunnel"] if n_["underground"] else (k_["elevated"] if n_["elevated"] else k_["ground"])
            place = ["Underground"] if n_["underground"] else ([] if n_["elevated"] else ["OnGround"])
            flags = ["Created"] + (["Moveable"] if len(n_["segs"]) == 2 else []) + place
            s = ['  <state xsi:type="NodeState">\n', vec("position", n_["x"], n_["y"], n_["z"], "    "),
                 "    <angle>0</angle>\n", f"    <terrainHeight>{f3(n_['g'])}</terrainHeight>\n",
                 "    <isCustomContent>false</isCustomContent>\n", f"    <id>{NODE_TYPE | i}</id>\n",
                 f"    <prefabName>{escape(prefab)}</prefabName>\n", "    <IntegrationEntry_List />\n",
                 f"    <flags>{' '.join(flags)}</flags>\n"]
            for slot in range(8):
                if slot < len(n_["segs"]):
                    sg = segments[n_["segs"][slot]]
                    A, B = nodes[sg["a"]], nodes[sg["b"]]
                    sd = unit(sg["ctrl"][0] - A["x"], sg["ctrl"][1] - A["z"])
                    ed = unit(sg["ctrl"][0] - B["x"], sg["ctrl"][1] - B["z"])
                else:
                    sd = ed = (0.0, 0.0)
                s.append("    <segmentsSave>\n" + vec("startDirection", sd[0], 0, sd[1], "      ")
                         + vec("endDirection", ed[0], 0, ed[1], "      ") + "    </segmentsSave>\n")
            for sgi in n_["segs"]:
                s.append(f"    <segmentsList>{sgi + 1}</segmentsList>\n")
            s.append("  </state>\n")
            parts.append("".join(s))
        for j, sg in enumerate(segments, start=1):
            A, B = nodes[sg["a"]], nodes[sg["b"]]
            mx, mz = float(sg["ctrl"][0]), float(sg["ctrl"][1])
            sd = unit(mx - A["x"], mz - A["z"]); ed = unit(mx - B["x"], mz - B["z"])
            parts.append("".join([
                '  <state xsi:type="SegmentState">\n', vec("position", mx, (A["y"] + B["y"]) / 2, mz, "    "),
                "    <angle>0</angle>\n", f"    <terrainHeight>{f3(float(ground(mx, mz)[0]))}</terrainHeight>\n",
                "    <isCustomContent>false</isCustomContent>\n", f"    <id>{SEGMENT_TYPE | j}</id>\n",
                f"    <prefabName>{escape(sg['prefab'])}</prefabName>\n", "    <IntegrationEntry_List />\n",
                f"    <startNodeId>{sg['a'] + 1}</startNodeId>\n", f"    <endNodeId>{sg['b'] + 1}</endNodeId>\n",
                vec("startPosition", A["x"], A["y"], A["z"], "    "), vec("endPosition", B["x"], B["y"], B["z"], "    "),
                vec("startDirection", sd[0], 0, sd[1], "    "), vec("endDirection", ed[0], 0, ed[1], "    "),
                # Invert is how the game drives on the left: with it, a one-way piece drives from its
                # start node to its end node, and a two-way piece keeps left. Checked in the game.
                # A slope stored deep end first has it the other way (see above).
                "    <smoothStart>true</smoothStart>\n    <smoothEnd>true</smoothEnd>\n"
                f"    <invert>{'true' if sg['invert'] else 'false'}</invert>\n",
                "  </state>\n"]))
        parts.append("</Selection>\n")
        with open(os.path.join(ROOT, out), "w", encoding="utf-8") as fh:
            fh.write("".join(parts))

        # a picture drawn from the file's own nodes and curves
        # the shaded preview of the natural land, also for "Wellington with roads.png"
        base = os.path.join(ROOT, frame.heightmap.replace(" with roads", "").replace(".png", " preview.png"))
        img = Image.open(base).convert("RGB").resize((2160, 2160), Image.LANCZOS)
        d = ImageDraw.Draw(img)
        px = lambda x, z: ((x + GAME_HALF) / (2 * GAME_HALF) * 2159, (GAME_HALF - z) / (2 * GAME_HALF) * 2159)
        for sg in segments:
            A, B = nodes[sg["a"]], nodes[sg["b"]]
            t = np.linspace(0, 1, 12)[:, None]
            curve = (1 - t) ** 2 * np.array([A["x"], A["z"]]) + 2 * (1 - t) * t * sg["ctrl"] + t ** 2 * np.array([B["x"], B["z"]])
            p = sg["prefab"]
            col = ((255, 220, 0) if p == kinds[sg["kind"]]["elevated"] else
                   (160, 0, 200) if p in (kinds[sg["kind"]]["tunnel"], kinds[sg["kind"]]["slope"]) else kinds[sg["kind"]]["colour"])
            d.line([px(*q) for q in curve], fill=col, width=3)
        for n_ in nodes:
            if len(n_["segs"]) == 1:
                x, y_ = px(n_["x"], n_["z"]); d.ellipse([x - 4, y_ - 4, x + 4, y_ + 4], outline=(255, 255, 255), width=2)
        pic = out.replace(".xml", " preview.png")
        img.save(os.path.join(ROOT, pic))

    by = defaultdict(float)
    for sg, L_ in zip(segments, lengths):
        by[sg["prefab"]] += L_
    grades = [abs(nodes[sg["a"]]["y"] - nodes[sg["b"]]["y"]) / L_ for sg, L_ in zip(segments, lengths)]
    print(f"{title}: {len(nodes)} nodes, {len(segments)} segments, {min(lengths):.1f} to {max(lengths):.1f} m long, "
          f"steepest {max(grades)*100:.1f}%")
    for p, L_ in sorted(by.items()):
        print(f"  {p:26s} {L_/1000:5.1f} km")
    for sg, L_ in zip(segments, lengths):
        g_ = abs(nodes[sg["a"]]["y"] - nodes[sg["b"]]["y"]) / L_
        if g_ > kinds[sg["kind"]]["grade"] + 0.005:
            print(f"  steep: {sg['prefab']} at {nodes[sg['a']]['x']:.0f},{nodes[sg['a']]['z']:.0f}, {g_*100:.1f}% over {L_:.0f} m")
    print(f"  places where a line stops: {sum(1 for n_ in nodes if len(n_['segs']) == 1)}")
    print(f"  wrote {out} and {pic}" if write else "  (not written: a later pass writes it)")
    res = []
    # the lines as the game draws them, plan and height, as the checker reads the file: wallpush's
    # trials judge the walls on these (on the quadratic's plan they missed walls the checker
    # finds, the land between two streets read up to a metre wider or narrower)
    Pout = game_profile(nodes, segments, kinds).points([n_["y"] for n_ in nodes], 9)
    Pgame = (Pout if Pout is not None else
             game_profile(nodes, segments, kinds, on=True).points([n_["y"] for n_ in nodes], 9) if GAME_LINES else None)
    for j_, sg in enumerate(segments):
        A, B = nodes[sg["a"]], nodes[sg["b"]]
        t = np.linspace(0, 1, 9)[:, None]
        xz = (1 - t) ** 2 * np.array([A["x"], A["z"]]) + 2 * (1 - t) * t * sg["ctrl"] + t ** 2 * np.array([B["x"], B["z"]])
        if Pout is not None:
            line = Line3D((float(x), float(h), float(z)) for x, h, z in Pout[j_])
        else:
            yy = A["y"] + (B["y"] - A["y"]) * t[:, 0]
            line = Line3D((float(x), float(h), float(z)) for (x, z), h in zip(xz, yy))
        line.upper = sg["layer"] >= 1 or not (sg["drawn_level"] or sg["tunnel"])
        line.prefab = sg["prefab"]
        line.game = Pgame[j_] if Pgame is not None else None
        if Pout is not None:
            line.ctrl = (float(sg["ctrl"][0]), float(sg["ctrl"][1]))     # the control point Move It saves
        # the way it was built from and its arcs along it, for the other file's clearances
        if "wi" in sg:
            line.way, line.sa, line.sb = ways[sg["wi"]], sg["sa"], sg["sb"]
        res.append(line)
    return res
