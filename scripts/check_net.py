"""Find problems in the road and rail network, from a dump of the running game or from the
build's own Move It files.

    python scripts/check_net.py [dump.json] [--shots N]
    python scripts/check_net.py --xml "true scale/Wellington roads.xml" --xml "true scale/Wellington railways.xml"

Without a file it asks the game for a fresh dump. With --xml it reads Move It files instead,
as one network, and needs no game. It reports:
  floating   a ground piece's centre line hangs more than 2 m over the ground a city would show
             (terrain_sim.py, detail heights on every tile) for 4 m or more, away from its
             nodes: the road over a scooped-out cut, which no real road has. Hovers of 1 to 2 m,
             or shorter, are listed and not counted. Move It files only (it needs the files to
             simulate the ground); --editor also lists the Map Editor's figure
  pillar     a node where the game stands a pillar (its winning piece is an elevated or bridge
             piece with a pillar, by the game's node priorities) has the pillar in the running
             lanes of a piece at least 2 m below it that it isn't joined to. A pillar only in
             the other piece's pavement or verge, as real piers often are, or over a tunnel, is
             listed and not counted
  swallowed  from a game dump only: a piece whose lanes run backwards, because the junctions at
             its ends took more than its length (lanes 0 to 2 m long are still drawn forward:
             listed, not counted)
  short      the same worked out from the game's corner rule (corners.py), so it needs no
             game: the cuts at a piece's two ends leave less than 1 m of it (black triangles);
             1 to 2 m is a tight piece the game still draws, listed and not counted
  longcut    a piece cut back more than 70 m at a junction, a merge so shallow that the game
             draws it as one long stretched junction level at the node's height; counted only
             where it leaves a step over 1 m on a grade, takes in another road's node, or meets
             far more shallowly than the real roads (a real long merge is listed)
  gap        a dead end stops within 15 m of another dead end, or within 6 m of another piece,
             without being joined to it, where the real roads join there (OSM: a torn join) or
             the end runs into the other piece. A dead end that copies a real road's end, with
             the other piece clear over or under it, is listed and not counted; so is a dead end
             at the map edge (where every line stops 40 m short for the user's outside
             connection) beside another line that reaches the edge there and is clear of it,
             and a road's dead end near a railway's, which never join end to end
  island     a group of road pieces, or of rail pieces, not joined to the largest group. A group
             of road that runs off the map edge and that the real roads open to cars (OSM) join
             to the rest only beyond the edge is listed, not counted: the build keeps it on
             purpose and the outside connection at the edge joins it
  crossing   two pieces cross without a junction and their collision ranges overlap in the
             game (collide: 7 m between centre lines under a city elevated piece, 8 m under a
             motorway one; two ground pieces always). Listed, not counted, where the real roads
             cross as tightly and the deck still leaves VEHICLE_HEAD
  overlap    two pieces not joined run side by side so that one's carriageway reaches into the
             other (the game's own widths, netinfo) by over 0.5 m, where their collision ranges
             meet, for 8 m or more outside the corner cut at a node they share. It is listed,
             not counted, where only the edge strips touch (up to 2 m) on a faithful copy of
             real roads that close (structure.json spacing and heights)
  tunnel     the game would heap up land the real place hasn't got: over a tunnel piece with
             under 4 m of ground (the game raises the land to 5 m over it) for 8 m or more, or
             beside a slope piece whose levelled line stands over 2 m above the land for 8 m or
             more ("height"). Where the real land (LiDAR DEM) is that high, the 16 m heightmap
             smeared a real ridge or bank and the heap puts it back: listed, not counted
  elevated   an elevated piece sits more than 1 m below the heightmap, so the game digs a trench
             for it, and the real road there is over 2 m above the deck for 8 m or more away
             from its nodes: a trench the real place hasn't got. Where the real road is at or
             under the deck it is listed and not counted
  water      a piece on the ground runs in the sea, or a bridge deck is too close to the water.
             A street on a real wharf or reclaimed strip that the heightmap reads as sea up to
             2 m deep, with the road and the real ground (DEM) over 1 m above the sea, is listed:
             its band lifts a dry strip under it as the real wharf is
  scar       a piece on the ground is well above or below the ground for a stretch, so the game
             would carve a big cutting or pile up a big embankment, and the real ground (LiDAR
             DEM at the built line) has no such cutting or bank: the built road is over 3 m
             off it the same way. A cut or bank the real road has too, which the 16 m heightmap
             smoothed away, is listed and not counted, and so is a stretch under another real
             road's bridge, where the DEM is that bridge's deck (a real underpass)
  steep      a piece climbs faster than its kind should, and faster than the real road or track
             between the same two places (a real steep street is listed, not counted); or a
             tunnel mouth's slope dives more than 3 m deeper than the game needs, or its open
             end is over 3 m off the real surface (a mouth the game needs is listed)
  kink       the line bends sharply where two pieces meet, or turns a long way within one piece,
             counted only where it is sharper than the real road or track (structure.json, or
             OpenStreetMap for a street it doesn't have) by more than KINK_ROAD / KINK_RAIL, or
             a piece bends tighter than its half width or its kerb runs backwards (pinches)
and, from scripts/checks_extra.py (which also drops the kinks of roundabout rings and the
overlaps of pieces a short piece apart on one line, such as at tunnel portals):
  short      a piece shorter than the junctions at its ends (black triangles; Move It files only)
  portal     a tunnel that comes out of the ground without a slope piece
  ramp       a ramp, or a street, meeting a motorway at a sharp angle, over 15 degrees sharper
             than the real join (a real sharp junction is listed)
  toosteep   a street steeper than the game itself allows, climbing over 1.5 m more or less
             than the real street between the same places (a real steep street is listed)
  sidecut    the land beside a ground piece rises or falls steeply (the game shows a cliff)
  wall       a ground road runs beside a lower ground piece it isn't joined to, over 2 m higher
             with less land between their edges than the lower one levels (5.7 m in a city, and
             2 m for where the ground's points fall), for 8 m or more, and over 2.5 m higher at
             the worst place: the lower piece's level takes the ground from under the higher
             road's edge and the sky shows under it. It counts whatever the real place has (a
             retaining wall, which the game can't draw). The road's own side hides one of 2 to
             2.5 m (seen in a city, 13 places of 14): listed, not counted
A fault the real place has too (from structure.json, the LiDAR DEM or OpenStreetMap) is printed
on a "(not counted)" line with its number and is not returned, so compare_builds and gate.py
count only what does not work in the game or is not faithful to the real place.
Each problem has a place in game coordinates. --shots N takes a screenshot of the first N,
saved in shots/ as check_01.jpg and so on. The list goes to shots/check.json, or to
shots/check_offline.json with --xml, so an offline run doesn't overwrite the game's own check
(on the 1.5x and 1.75x maps to shots/1.5x/ and shots/1.75x/; --out names another file).

The map is the one whose folder the --xml files are in, or --map (true scale by default), and
the ground is that map's "with roads" heightmap unless --heightmap names another. Its scale sets
the roundabout limits, and the real structure (structure.json, true scale) is moved onto it.
"""
import argparse
import heapq
import json
import math
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game
import maps
import checks_extra   # the newer checks, and the false alarms they take away
import corners
import separate

# The game's collision test between two pieces (NetSegment.OverlapQuad with
# ItemClass.CheckCollisionType): each piece fills heights y + m_minHeight to y + m_maxHeight
# (shots/netinfo.json: ground 0 to 5, slope -1 to 12, tunnel -1 to 5, city elevated and bridge -2
# to 5, motorway, ramp and large-road elevated and bridge -3 to 5, the long-span bridges up to 45
# and Train Track Bridge 10) and is Terrain (ground, slope), Elevated or Underground (tunnel).
# Two Terrain pieces always collide; Elevated over Terrain when the elevated piece's bottom is no
# higher than the ground piece's top; Underground under Terrain when the ground piece's bottom
# is no higher than the tunnel's top; two Elevated or two Underground when the ranges overlap.
LOW_ELEVATED = ("Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway", "HighwayRamp",
                "Large Road", "Large Oneway", "Medium Road", "Large Road with Tree Median")
TALL_BRIDGE = {"Highway Bridge": 45.0, "Two Lane Highway Bridge": 45.0, "Four Lane Highway Bridge": 45.0,
               "Asymmetric Highway Bridge": 45.0, "Large Road Bridge": 45.0, "Large Oneway Bridge": 45.0,
               "Large Oneway Road Bridge": 45.0, "Train Track Bridge": 10.0}
UNDER_ANGLE = 30.0   # a ground piece running at this angle or more to a deck over it is passing under it, not beside it
VEHICLE_HEAD = 4.0   # a deck this far over the lower road (built height between them plus the deck's
                     # m_minHeight) still leaves room for its traffic: a crossing as tight as the real
                     # one that keeps this much is listed, not counted
REAL_CROSS = 15.0    # the real lines crossing within this of the built crossing are the real one
# Overlaps, with the game's widths (corners.half_width) and edge strips (m_pavementWidth from
# shots/netinfo.json for city roads, separate.SHOULDER for motorway, ramp and rail pieces). Two
# pieces that both have a verge may lie verge on verge, so their sealed widths are what must not
# meet; otherwise one piece's carriageway (half width less its strip) must not reach into the
# other's full width. The intrusion is how far it does.
OVERLAP_TOL = 0.5    # an intrusion of no more than this is a touch, not an overlap (pairs 0.2 to 0.5 m
                     # into each other where a carriageway pair comes together for a tunnel or the
                     # map edge)
OVERLAP_REAL_MAX = 2.0  # an intrusion over this lies lanes on lanes or a kerb in a lane: it counts even
                     # where the real roads are as close (the build needs another piece or a join)
REAL_SPACING_TOL = 2.0  # up to OVERLAP_REAL_MAX it is listed when the built spacing is no more than this
REAL_DY_TOL = 3.0    # under the real spacing and the height between the pieces within this of the real
OVERLAP_DECK_DY = 5.0  # two elevated pieces closer in height than this (an elevated piece's collision
                     # range reaches 5 m over its deck) overlapping by any width count
POINTS_MAX = 150.0   # metres: two tracks from one node overlapping no further than this from it are points
OVERLAP_SAME_DY = 1.0  # two ground pieces overlapping with more than this between their heights count
                     # (one pavement hangs over or is buried in the other)
REAL_OVERLAP_NEAR = 6.0 # the real line each piece copies is the nearest running its way within this
CUT_PAD = 2.0        # near a node the two share (within 3 hops), the corner cut there plus this is
                     # left out: the game merges the pieces inside it. Until 6 December 2026 the
                     # allowance eased off over a guessed 90 m from any shared node instead
TUNNEL_TOP = 5.0     # the game raises the land to this far over a tunnel piece where it is lower
                     # (m_maxHeight 5 in shots/netinfo.json; portals.TUNNEL_TOP; measured in the game
                     # as 4.8 to 5.3 m of cover left alone). Cover between 5 and 7 m changes nothing
HEAP_MIN = 1.0       # a heap (TUNNEL_TOP less the cover) over this, standing this far over the real
HEAP_LEN = 8.0       # bare earth too, for this far along a tunnel piece counts
SLOPE_TOP = 12.0     # a slope levels the land to this far over the road at its start node,
SLOPE_DEEP = 10.0    # the depth under the ground a mouth takes to pass the old slope test; only the
                     # steep test's spare-dive measure uses it now, since before SLOPE_FROM the game
                     # raises land only to 0.75 SLOPE_TOP and a mouth 9 to 10 m deep heaps nothing
SLOPE_RAISE = 2.0    # the levelled line standing this far over the land...
SLOPE_SPIKE = 3.0    # a heap shorter than SLOPE_RUN is listed only up to this high (the step at
                     # SLOPE_FROM gives 2.0 to 2.2 m spikes; higher is a lump, not the step)
SLOPE_RUN = 8.0      # ...for this far (two samples) heaps it up; the real land beside the cutting is
SLOPE_SIDES = (2.0, 5.7)  # read this far beyond the slope's edges (the city's levelled band is 5.7 m)
SLOPE_SPARE = 3.0    # a steep slope whose mouth could be this much higher and still pass the slope
                     # test (SLOPE_DEEP, SLOPE_RAISE) dives deeper than the game needs. 3 m is the
                     # same tolerance as structure.DIFF_MIN; real approaches here are 0.6-4.4%
SLOPE_WIDTH = (-1.0, -0.5, 0.5, 1.0)  # the spare-dive test reads the land at these fractions of
                     # the half width either side of the centre line too, and takes the lowest (as
                     # portals.py's planner does for its fill). The game levels the slope's whole
                     # width, so a raised mouth on a hillside heaps the land under the low edge
                     # first: at 1.75x residential (-4389, 3566), 2.7 m there against 1.8 m on the
                     # centre line, which called a mouth the planner had kept from heaping
                     # "deeper than needed"
STEEP_REAL = 1.5     # a piece over its GRADE counts only when its climb differs from the real climb
STEEP_REAL_PER = 0.02  # between its two ends by more than STEEP_REAL m or this share of its length
STEEP_MATCH = 20.0   # the real line is the nearest one running the same way within this (structure.MATCH)
SLOPE_FROM = 0.25    # The game levels only from this far along (NetSegment.TerrainUpdated with
                     # the tunnel AI's GetTerrainModifyRange); before it, it only raises the land
                     # to 0.75 SLOPE_TOP over the road. The offset falls on the smoothstep
                     # s(t) = 3t^2 - 2t^3, and the road between two level-ended nodes follows
                     # the same curve, so the levelled line is road + SLOPE_TOP (1 - s(t)). (Until
                     # 6 December 2026 this was a straight line from 12.5 m over the road; that
                     # flagged slopes whose road rises less than 12 m that the game leaves alone.)
STEP = 4.0           # metres between samples along each piece
CELL = 40.0
SEA = 40.0           # sea level, set with the game's sea level tool
DECK_MIN = 42.0      # a bridge deck over the sea should be at least this high
WET_REAL_DEPTH = 2.0 # a ground piece in water no deeper than this, standing WET_REAL_UP over the sea on
WET_REAL_UP = 1.0    # real ground (DEM) that high too, is on a real wharf the heightmap missed: listed
WET_LEN = 8.0        # a piece counts as in the sea when this much of it is over water; less is
                     # the coast blurring between heightmap cells
SCAR = 4.0           # a ground piece this far above or below the ground...
SCAR_LEN = 20.0      # ...for this far makes a cutting or embankment worth looking at
SCAR_REAL = 3.0      # ...and counts only where the built road is also more than this off the real
                     # bare ground (LiDAR DEM, 2 m, sampled at the built line, so a line pushed onto
                     # a real bank still counts) the same way: the tolerance of structure.DIFF_MIN
KINK_ROAD, KINK_RAIL = 20.0, 10.0   # sharpest bend where two pieces meet, in degrees
TURN = 60.0          # most a single piece should turn along its length...
RING_LEN = 400.0     # ...except on a roundabout: a closed loop no longer than this (a ring of
RING_ROUND = 0.25    # up to 60 m radius, roundabout.py) whose nodes' distances from its centre
                     # vary by less than this share of their mean. RING_LEN is for true scale;
                     # roundabout.py scales its radius with the map, and so does check()
GAP_ENDS = 15.0      # two dead ends closer than this and not joined are a torn join
GAP_SIDE = 6.0       # a dead end closer than this to the side of a piece it isn't joined to
GAP_TORN = 25.0      # a dead end this close (real metres) to a piece it isn't joined to is a torn join
                     # too where the real roads the two copy meet at a point within this of the end
                     # (Ferry Street stopped 19.4 m short of Ludlam Street at the Seatoun Tunnel,
                     # 722,-5921 on true scale residential, where the three real legs meet)...
GAP_TORN_ROUND = 100.0  # ...and the two are not joined within this (real metres) along the network: a
                     # turning head or a hooked stub lies as close to the street it has just left
BUILDING_REACH = 300.0  # metres: a building's own road with no ordinary street this near has nothing to join
JOINED = 40.0        # pieces within this far of a dead end along the network count as joined to it
FLOAT_COUNT = 2.0    # a ground piece hanging this far over the city ground (terrain_sim's final
                     # ground, detail heights on all tiles) counts as floating. It equals
                     # terrain_sim.FLOAT; below it the simulation's error (rms 0.25 to 0.35 m against
                     # the city readings, on 16 m points where the city has 4 m detail) and the road's
                     # own edge hide it. 1 to 2 m (check_ground.FLOAT up to this) is listed only
FLOAT_SAMPLES = 3    # ...for at least this many samples in a row (check_ground.samples spaces them
                     # L / ceil(L / 2) apart, at most 2 m, so three can span under 4 m: Raroa
                     # Crescent's 2.45 m over 3.8 m was missed when this was a 4 m length), leaving
                     # out check_ground.SKIP = 8 m at each end, where the junction wedge decides
                     # the ground and the simulation is weakest. Until 6 December 2026 floating was
                     # a plan-only test against the Map Editor's 22 m band, and about 245 of its
                     # 254 places on true scale had no hover in a city at all
FLOAT_NEAR = 1.5     # a hover over this...
FLOAT_NEAR_RUN = 10.0  # ...for this far or more also counts where the line that set the ground under it
FLOAT_CAUSE_OFF = 1.5  # is more than this off its own real surface: SH2's seaward edge over the
                     # Wairarapa Line, built 2 to 2.5 m under the real track, hangs 1.5 to 2 m for
                     # 14 to 49 m. Over 10 m the simulation's 0.25-0.35 m error can't make 1.5 m
PILLAR_HALF = 3.0    # the half size of a node's pillar (pillars.py's PILLAR_HALF), until the pillar
                     # buildings' own sizes are dumped from the game: a pillar whose middle is closer
                     # than this to a lane's edge stands in the lane
PILLAR_UNDER = 2.0   # a piece at least this far under the node is under the deck; closer in height
                     # it is a crossing, not a pillar fault
# The game gives a node the pillar of its winning piece (RoadBridgeAI.GetNodeBuilding,
# TrainTrackBridgeAI.GetNodeBuilding), the one with the highest GetNodeInfoPriority (NetNode.cs
# 2080-2100; ties go to the first), with no height test. Priorities from the decompiled AIs: a
# ground road m_halfWidth + 1000, a road slope + 100, a road tunnel + 200, rail on the ground
# + 11000, a rail slope + 9000, a rail tunnel + 10000, an elevated or bridge piece with a pillar
# m_halfWidth (rail + 2000 beside an Outside node), and without one m_halfWidth - 1000. These
# bridge pieces have no node pillar (m_bridgePillarInfo null in shots/netinfo.json; they stand on
# middle pillars instead):
NO_PILLAR = {"Highway Bridge", "Two Lane Highway Bridge", "Four Lane Highway Bridge", "Asymmetric Highway Bridge",
             "Large Road Bridge", "Large Oneway Bridge", "Large Oneway Road Bridge"}
# m_pavementWidth (shots/netinfo.json): the strip at each side of a piece outside its lanes. A
# piece's lanes reach m_halfWidth - m_pavementWidth from its centre line
PAVEMENT = {"Basic Road": 3.0, "Oneway Road": 3.0, "Highway": 2.0, "HighwayRamp": 2.0, "Two Lane Highway": 2.0,
            "Four Lane Highway": 2.0, "Asymmetric Highway": 1.4, "Train Track": 1.875, "Small 4 Lane Road": 2.4,
            "Small 3 Lane 1 Way Road": 3.5, "Small 4 Lane 1 Way Road": 2.4, "Large Road": 5.0, "Large Oneway": 5.0,
            "Medium Road": 4.8, "Large Road with Tree Median": 5.4,
            "Basic Road Elevated": 3.0, "Basic Road Bridge": 3.0, "Oneway Road Elevated": 3.0, "Oneway Road Bridge": 3.0,
            "Basic Road Slope": 5.0, "Oneway Road Slope": 5.0, "Train Track Elevated": 1.25, "Train Track Bridge": 1.25,
            "Asymmetric Highway Elevated": 2.0, "Asymmetric Highway Bridge": 2.0, "Small 4 Lane Road Slope": 4.4,
            "Small 3 Lane 1 Way Road Slope": 5.5, "Small 4 Lane 1 Way Road Slope": 4.4, "Large Road Slope": 7.0,
            "Large Oneway Road Slope": 7.0}
ELEV_BELOW = 1.0     # an elevated or bridge deck this far under the heightmap is dug into the land: the
                     # game lowers the ground to 1.5 m under it (m_lowerTerrain, terrain_sim lower_off)
ELEV_REAL = 2.0      # it counts only where the real surface (structure.json of the same mode within
ELEV_NEAR = 8.0      # ELEV_NEAR m, otherwise the LiDAR DEM) is more than ELEV_REAL over the deck...
ELEV_RUN = 8.0       # ...for ELEV_RUN m or more, more than ELEV_NEAR from either node: the build has
                     # put the road too low. 2 m is twice the 1 m the candidate test allows; 8 m is
                     # the stretch near each node that the junction decides (check_ground.SKIP)
SWALLOW_SPAN = 2.0   # a piece whose lanes are shorter than this, or run backwards, has been eaten...
SWALLOW_COUNT = 0.3  # ...but only lanes shorter than this are a fault: lanes this to 2 m long still run
                     # forward and the junction meshes either side meet. Not 0: the game puts the
                     # corner at t = 1 for a piece it swallows whole, so its lanes come out +-0.0 m
                     # (14 such in shots/check.json), and offline short counts the same pieces
SHORT_COUNT = 1.0    # offline (corners.py), a piece with less than this left counts as short. The
                     # model is within about 1 m of the game's lanes (shots/check.json against the
                     # offline list, 6 December 2026: 45 swallowed places against 44 short, spans
                     # within about 1 m), so 1 to corners.SPAN (2 m) is a tight piece the game still
                     # draws, as where real junctions are that close: listed, not counted. Not for
                     # motorway ramps (short_limit): that dump is of the UK-piece build, and like
                     # for like three slip roads the model put at 1.3 to 1.8 m ran backwards in the
                     # game (-947,2146 at -6.7 m), while city roads agreed within 0.3 m
RAMP_PIECES = ("HighwayRamp",)   # and the UK pack's slip roads (base name ending "Slip Road")


def short_limit(prefab):
    """The span under which a piece counts as short offline: corners.SPAN for motorway ramps and
    slip roads, where the model's 1 to 2 m is not borne out by the game, SHORT_COUNT otherwise."""
    import corners
    b = base_name(prefab)
    return corners.SPAN if b in RAMP_PIECES or b.endswith("Slip Road") else SHORT_COUNT

# half widths of the pieces, for the Move It files (a dump carries the game's own)
HALF_WIDTH = {"Highway": 11.0, "Two Lane Highway": 8.0, "Four Lane Highway": 13.0,
              "Asymmetric Highway": 10.4, "HighwayRamp": 6.0, "Train Track": 5.0,
              "Basic Road": 8.0, "Medium Road": 16.0, "Large Road": 16.0, "Large Road with Tree Median": 16.0,
              "Oneway Road": 8.0, "Large Oneway": 16.0,
              "Small 4 Lane Road": 8.0, "Small 3 Lane 1 Way Road": 8.0, "Small 4 Lane 1 Way Road": 8.0, "Twoway Bus Only Expressway": 8.0}
MOTORWAY = ("Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway")
CITY = ("Basic Road", "Medium Road", "Large Road", "Large Road with Tree Median", "Oneway Road", "Large Oneway", "Small 4 Lane Road",
        "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road", "Twoway Bus Only Expressway")
GRADE = {**{k: 0.09 for k in MOTORWAY}, "HighwayRamp": 0.10, **{k: 0.20 for k in CITY}, "Train Track": 0.04}
# The UK Road Project motorway pack (make_networks.py --uk-motorways, ukmotorway.py). Its pieces
# are named "1718180429.UKR-MW 4L2W-24 L_Data" and so on: the ground piece ends in "_Data" and
# the elevated, bridge, slope and tunnel versions in " E", " B", " S" and " T". The base name is
# the name without that ending. Half widths from the game's prefabs dump.
UK_PACK = "1718180429.UKR-MW "
UK_VERSION = {"_Data": "ground", " E": "elevated", " B": "elevated", " S": "slope", " T": "tunnel"}
UK_HALF_WIDTH = {"4L2W-24 L": 12.0, "4L2W-24 NL": 12.0, "4L2W-24 L SB": 12.0, "4L2W-24 NL SB": 12.0,
                 "6L2W-30": 15.0, "6L2W-30 SB": 15.0, "8L2W-36": 18.0, "8L2W-36 SB": 18.0,
                 "1L1W-9 Slip Road": 6.0, "2L1W-12 Slip Road": 7.0, "3L1W-15 Slip Road": 8.5}
for _k, _v in UK_HALF_WIDTH.items():
    HALF_WIDTH[UK_PACK + _k] = _v
    GRADE[UK_PACK + _k] = 0.10 if "Slip Road" in _k else 0.09


def _uk_split(p):
    """A UK pack piece's name as (base name, version), or None for any other piece."""
    if p.startswith(UK_PACK):
        for end, version in UK_VERSION.items():
            if p.endswith(end):
                return p[:-len(end)], version
    return None
XSI = "{http://www.w3.org/2001/XMLSchema-instance}type"


def bezier(b, n):
    t = np.linspace(0, 1, n)[:, None]
    a, b1, c, d = (np.array(p, float) for p in b)
    return ((1 - t) ** 3) * a + 3 * ((1 - t) ** 2) * t * b1 + 3 * (1 - t) * t * t * c + (t ** 3) * d


def kind_of(prefab):
    p = prefab or ""
    uk = _uk_split(p)
    if uk:
        return uk[1]
    if p.endswith("Tunnel"):
        return "tunnel"
    if p.endswith("Slope"):
        return "slope"
    if p.endswith("Elevated") or p.endswith("Bridge"):
        return "elevated"
    return "ground"


def base_name(prefab):
    """The piece's name without its Elevated, Bridge, Slope or Tunnel version."""
    p = prefab or ""
    uk = _uk_split(p)
    if uk:
        return uk[0]
    for suffix in ("Elevated", "Bridge", "Slope", "Tunnel"):
        if p.endswith(suffix):
            p = p[:-len(suffix)].rstrip()
            break
    return "Large Oneway" if p == "Large Oneway Road" else p


def game_middle(A, sd, B, ed, smooth=True):
    """NetSegment.CalculateMiddlePoints in three dimensions: the two middle points of the cubic
    the game draws from ends A and B (x, y, z) and the directions leaving them, sd and ed, each
    with its plan part of length 1 and its y the rise per metre in plan. The plan crossing of the
    two directions is found as Line2.Intersect does. smooth: the segment's own centre line
    (NetSegment's bezier, which the dump records) is worked out with both ends smooth, so a
    straight piece takes its middle points 0.3 of its length in; a corner mesh at a node that
    isn't a Middle node uses 0.15 (corners._middle, in plan)."""
    A, sd, B, ed = (np.asarray(v, float) for v in (A, sd, B, ed))
    d = np.array([B[0] - A[0], B[2] - A[2]]); dist = float(np.hypot(*d))
    u_ = d / dist if dist > 0 else d
    s2, e2 = sd[[0, 2]], ed[[0, 2]]
    k = 0.3 if smooth else 0.15
    if s2 @ e2 < -0.999 and s2 @ u_ > 0.999:
        return A + sd * dist * k, B + ed * dist * k
    if s2 @ e2 >= -0.999:
        M = np.array([s2, -e2]).T
        if abs(np.linalg.det(M)) > 1e-12:
            u, v = np.linalg.solve(M, d)
            u = min(max(u, dist * 0.1), dist); v = min(max(v, dist * 0.1), dist); D = u + v
            return A + sd * min(u, D * 0.3), B + ed * min(v, D * 0.3)
    return A + sd * dist * 0.3, B + ed * dist * 0.3


def load_xml(paths, curve="game"):
    """Read Move It files into the same shape as a game dump. Node and segment numbers are
    offset by a million per file so they stay apart.

    Each segment's curve is the one the game draws (curve="game", since 11 December 2026). A Move
    It file gives the game only the two ends and a control point, from which the game takes the
    two end directions in plan; NetSegment.CalculateSegment then sets each direction's rise
    (FindDirection) and CalculateMiddlePoints makes the middle points. The rise is 0 at a node
    that isn't a Middle node (every piece the build uses has flat junctions), and at a Middle
    node it is the piece's own grade held between 0 and the grade the other piece leaves the
    node at, so the line is level where the two pieces climb away from the node in the same
    sense (a crest or a dip). The game samples the terrain for a ground piece's grade; the
    straight grade between the nodes is used here (a ground piece levels the land to its own
    line, so the two agree). Node types are corners.node_type's. The saved control point is kept
    as "control". Against the game's dump of true scale residential (9 December), on the 26662
    pieces whose ends and end directions match the committed file (11 December), points at the
    same parameter are within 2 cm in plan and 2 mm in height on 99% of them; 118 are over 5 cm
    (the worst 4.1 m in plan, a near-straight piece on the edge of the game's straight test, and
    0.4 m in height). curve="saved" gives what was read before: the quadratic through the saved
    control point, written as the equivalent cubic, with the height running straight from one
    end to the other (on the same pieces, over 1 m from the game's point at the same parameter
    on 9997 of them, up to 19 m, and up to 2.2 m in height, and about 2 m off its path on the longest pieces). The build's own stages
    (seawall.py, medians.py) still read that, so that this change moves no built file."""
    nodes, segs, unknown = [], [], set()
    vec = lambda e: np.array([float(e.find(k).text) for k in ("x", "y", "z")])
    for f, path in enumerate(paths):
        base = (f + 1) * 1_000_000
        states = ET.parse(path).getroot().findall("state")
        pos = {}
        for s in states:
            if s.get(XSI) != "NodeState":
                continue
            idx = int(s.find("id").text) & 0xFFFFFF
            pos[idx] = vec(s.find("position"))
            th = s.find("terrainHeight")
            nodes.append({"id": base + idx, "prefab": s.find("prefabName").text, "pos": pos[idx].tolist(),
                          "ground": float(th.text) if th is not None else None,
                          "flags": s.find("flags").text or "", "file": path})
        for s in states:
            if s.get(XSI) != "SegmentState":
                continue
            idx = int(s.find("id").text) & 0xFFFFFF
            a, b = int(s.find("startNodeId").text), int(s.find("endNodeId").text)
            A, B, C = pos[a], pos[b], vec(s.find("position"))
            c1 = A + 2 / 3 * (C - A); c1[1] = A[1] + (B[1] - A[1]) / 3
            c2 = B + 2 / 3 * (C - B); c2[1] = A[1] + 2 * (B[1] - A[1]) / 3
            prefab = s.find("prefabName").text
            if base_name(prefab) not in HALF_WIDTH:
                unknown.add(prefab)
            inv = s.find("invert")
            invert = inv is None or (inv.text or "").strip().lower() == "true"
            segs.append({"id": base + idx, "prefab": prefab, "a": base + a, "b": base + b,
                         "bez": [A.tolist(), c1.tolist(), c2.tolist(), B.tolist()],
                         "control": C.tolist(), "curve": curve,
                         "halfWidth": HALF_WIDTH.get(base_name(prefab), 8.0), "file": path,
                         "invert": invert, "flags": "Created, Invert" if invert else "Created"})
    if unknown:
        print("pieces with no known width, taken as 8 m: " + ", ".join(sorted(unknown)))
    if curve == "game":
        _game_curves(nodes, segs)
    return {"nodes": nodes, "segments": segs}


def _game_curves(nodes, segs):
    """Replace each segment's "bez" in load_xml's network with the curve the game draws (see
    load_xml)."""
    import corners
    npos = {n["id"]: np.asarray(n["pos"], float) for n in nodes}
    ends = defaultdict(list)           # node -> (segment, end letter, plan direction leaving it)
    for s in segs:
        A, B, C = npos[s["a"]], npos[s["b"]], np.asarray(s["control"], float)
        for e, P in (("a", A), ("b", B)):
            v = (C - P)[[0, 2]]
            n = float(np.hypot(*v))
            if n < 1e-9:               # control point on the node: the game's chord direction
                Q = B if e == "a" else A
                v = (Q - P)[[0, 2]]; n = float(np.hypot(*v)) or 1.0
            ends[s[e]].append((s, e, v / n))
    kind = {}
    for nid, es in ends.items():
        kind[nid] = corners.node_type([(s["prefab"], d, (e == "b") == bool(s["invert"])) for s, e, d in es])
    for s in segs:
        A, B = npos[s["a"]], npos[s["b"]]
        L = float(np.hypot(*(B - A)[[0, 2]]))
        dirs = {}
        for s2, e, d in ends[s["a"]] + ends[s["b"]]:
            if s2 is s:
                dirs[e] = d
        out = []
        for e in ("a", "b"):
            nid = s[e]; P = npos[nid]; Q = B if e == "a" else A
            rise = 0.0
            if kind[nid] == "Middle":
                own = (Q[1] - P[1]) / max(L, 0.001)
                other = [(s2, e2) for s2, e2, _ in ends[nid] if s2 is not s]
                if other:
                    s2, e2 = other[0]
                    P2 = npos[s2["b"] if e2 == "a" else s2["a"]]
                    nb = (P2[1] - P[1]) / max(float(np.hypot(*(P2 - P)[[0, 2]])), 0.001)
                    rise = float(game_rise(own, nb))
            out.append(np.array([dirs[e][0], rise, dirs[e][1]]))
        m1, m2 = game_middle(A, out[0], B, out[1])
        s["bez"] = [A.tolist(), m1.tolist(), m2.tolist(), B.tolist()]


def game_rise(own, nb):
    """FindDirection's rise per metre at a Middle node: the piece's own grade towards its far
    end (own), held between 0 and minus the grade the other piece leaves the node at (nb), so
    the line is level where the two climb away from the node in the same sense. Arrays too."""
    own, nb = np.asarray(own, float), np.asarray(nb, float)
    return np.where(nb > 0, np.minimum(np.maximum(own, -nb), 0.0), np.minimum(np.maximum(own, 0.0), -nb))


class GameProfile:
    """The height the game draws along each piece of a network whose node heights are still
    being worked out (netbuild), as _game_curves has it for a finished file: level out of every
    node that isn't a Middle node, at the piece's own grade held by game_rise at a Middle node,
    with the middle points game_middle places. The plan is fixed when this is made; heights()
    then gives, for any node heights, the height at given shares of each piece's length in
    plan, so a caller that samples its own plan curve (netbuild's quadratic through the control
    point, about a metre at most off the game's path) reads the game's height at the same
    distance along.

    A, B, C: (pieces, 2) plan ends and control point; a, b: node indices; prefabs: each piece's
    prefab (for corners.node_type); invert: each piece's Invert flag; shares: {name: (pieces, n)
    shares of the plan length, 0 to 1} to precompute."""
    NT = 33

    def __init__(self, A, B, C, a, b, prefabs, invert, shares):
        import corners
        A, B, C = (np.asarray(v, float).reshape(-1, 2) for v in (A, B, C))
        self.a, self.b = np.asarray(a, int), np.asarray(b, int)
        n = len(A)

        def unit(v, fb):
            L = np.hypot(v[:, 0], v[:, 1])
            v = np.where((L < 1e-9)[:, None], fb, v)
            L = np.hypot(v[:, 0], v[:, 1])
            return v / np.maximum(L, 1e-9)[:, None]
        sd, ed = unit(C - A, B - A), unit(C - B, A - B)
        self.L = np.maximum(np.hypot(*(B - A).T), 0.001)
        ends = defaultdict(list)
        for j in range(n):
            ends[int(self.a[j])].append((j, "a", sd[j]))
            ends[int(self.b[j])].append((j, "b", ed[j]))
        # at an end on a Middle node: the far node of the other piece there, and its length
        self.far = np.full((n, 2), -1, int)
        self.Lo = np.ones((n, 2))
        for nid, es in ends.items():
            if len(es) != 2 or corners.node_type(
                    [(prefabs[j], d, (e == "b") == bool(invert[j])) for j, e, d in es]) != "Middle":
                continue
            for j, e, _ in es:
                j2, e2 = next((j2, e2) for j2, e2, _ in es if j2 != j) if es[0][0] != es[1][0] else (None, None)
                if j2 is None:
                    continue
                c = 0 if e == "a" else 1
                self.far[j, c] = self.b[j2] if e2 == "a" else self.a[j2]
                self.Lo[j, c] = self.L[j2]
        # the middle points, as game_middle places them (their plan doesn't depend on the rise)
        M1, M2 = np.zeros((n, 2)), np.zeros((n, 2))
        for j in range(n):
            m1, m2 = game_middle((A[j, 0], 0.0, A[j, 1]), (sd[j, 0], 0.0, sd[j, 1]),
                                 (B[j, 0], 0.0, B[j, 1]), (ed[j, 0], 0.0, ed[j, 1]))
            M1[j], M2[j] = m1[[0, 2]], m2[[0, 2]]
        self.da, self.db = np.hypot(*(M1 - A).T), np.hypot(*(M2 - B).T)
        self.plan = np.stack([A, M1, M2, B], 1)                                      # (pieces, 4, 2)
        t = np.linspace(0, 1, self.NT)[:, None]
        bern = np.concatenate([(1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3], 1)    # (NT, 4)
        P = np.einsum("tk,pkc->ptc", bern, np.stack([A, M1, M2, B], 1))
        F = np.concatenate([np.zeros((n, 1)), np.cumsum(np.hypot(*np.diff(P, axis=1).transpose(2, 0, 1)), 1)], 1)
        F = F / np.maximum(F[:, -1:], 1e-9)
        self.W = {}
        r = np.arange(n)[:, None]
        for name, s in shares.items():
            s = np.clip(np.asarray(s, float), 0, 1)
            i = np.clip((F[:, None, :] <= s[:, :, None]).sum(-1) - 1, 0, self.NT - 2)
            f0, f1 = F[r, i], F[r, i + 1]
            w = np.where(f1 - f0 > 1e-12, (s - f0) / np.maximum(f1 - f0, 1e-12), 0.0)
            self.W[name] = bern[i] * (1 - w)[..., None] + bern[i + 1] * w[..., None]    # (pieces, n, 4)

    def _controls(self, y):
        y = np.asarray(y, float)
        ya, yb = y[self.a], y[self.b]
        ra = np.where(self.far[:, 0] >= 0,
                      game_rise((yb - ya) / self.L, (y[np.maximum(self.far[:, 0], 0)] - ya) / self.Lo[:, 0]), 0.0)
        rb = np.where(self.far[:, 1] >= 0,
                      game_rise((ya - yb) / self.L, (y[np.maximum(self.far[:, 1], 0)] - yb) / self.Lo[:, 1]), 0.0)
        return np.stack([ya, ya + ra * self.da, yb + rb * self.db, yb], 1)       # (pieces, 4)

    def heights(self, y, name):
        """(pieces, n) heights at the shares named, for node heights y."""
        return np.einsum("pnk,pk->pn", self.W[name], self._controls(y))

    def points(self, y, n):
        """(pieces, n, 3) points of the game's own curve at n even steps of its parameter, as
        load_xml reads them from a finished file."""
        t = np.linspace(0, 1, n)[:, None]
        bern = np.concatenate([(1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3], 1)
        xz = np.einsum("tk,pkc->ptc", bern, self.plan)
        h = np.einsum("tk,pk->pt", bern, self._controls(y))
        return np.stack([xz[..., 0], h, xz[..., 1]], -1)


def cross_all(PA, PB):
    """Where the straight pieces of polyline PA cross those of PB in plan (points are x, y, z),
    as arrays of piece index along each and fractions along those pieces."""
    p1, p2 = PA[:-1, None, :][..., [0, 2]], PA[1:, None, :][..., [0, 2]]
    q1, q2 = PB[None, :-1, :][..., [0, 2]], PB[None, 1:, :][..., [0, 2]]
    r = p2 - p1; s = q2 - q1; qp = q1 - p1
    den = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (qp[..., 0] * s[..., 1] - qp[..., 1] * s[..., 0]) / den
        u = (qp[..., 0] * r[..., 1] - qp[..., 1] * r[..., 0]) / den
    hit = (np.abs(den) >= 1e-9) & (t >= 0) & (t <= 1) & (u >= 0) & (u <= 1)
    i, j = np.nonzero(hit)
    return i, j, t[i, j], u[i, j]


REACH_CACHE = {}


def build_reach(segs, hops=3):
    """For each segment, the nodes reachable within a few segments, stopping at junctions of
    three or more."""
    REACH_CACHE.clear()
    by_node = defaultdict(list)
    for s in segs:
        by_node[s["a"]].append(s); by_node[s["b"]].append(s)
    for s in segs:
        seen, frontier = set(), {s["a"], s["b"]}
        for _ in range(hops):
            seen |= frontier
            nxt = set()
            for n in frontier:
                if len(by_node[n]) > 2:
                    continue
                for t in by_node[n]:
                    nxt |= {t["a"], t["b"]}
            frontier = nxt - seen
        seen |= frontier
        # and, at a tunnel portal, the far ends of the pieces either side of it along its own
        # line: a slope and the tunnel piece one beyond it (or the ground piece one beyond the
        # slope) lie close beside each other on a bend, but the tunnel isn't drawn and the slope
        # is the mouth, so nothing overlaps in the game. Only for tunnel and slope pieces: on the
        # ground, two pieces one apart overlapping at a sharp bend can be a real fault.
        nextdoor = set()
        if kind_of(s["prefab"]) in ("tunnel", "slope"):
            nextdoor = {t["b"] if t["a"] == n else t["a"]
                        for n in (s["a"], s["b"]) if len(by_node[n]) == 2 for t in by_node[n] if t is not s}
        REACH_CACHE[s["id"]] = {n for n in seen if len(by_node[n]) > 2} | {s["a"], s["b"]} | nextdoor


HEIGHTMAP = os.path.join("true scale", "Wellington with roads.png")


def ground_sampler(heightmap=None):
    """Ground height under any points, from the heightmap the scripts use. In the game the
    ground has been reshaped around the pieces, so this is the ground before any of that."""
    import netbuild as nb
    path = heightmap or HEIGHTMAP
    frame = nb.Frame(path if os.path.isabs(path) else os.path.join(game.ROOT, path), -41.27, 174.82, 1.0)
    return lambda x, z: frame.ground(x, z)


def runs(mask, ds):
    """Stretches where mask holds, as (first sample, last sample, length in metres)."""
    out, start = [], None
    for k, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = k
        elif not m and start is not None:
            out.append((start, k - 1, float(ds[start:k - 1].sum())))
            start = None
    return out


def angle(u, v):
    """Angle between two plan directions, in degrees."""
    nu, nv = math.hypot(*u), math.hypot(*v)
    if nu < 1e-6 or nv < 1e-6:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, (u[0] * v[0] + u[1] * v[1]) / (nu * nv)))))


def end_dir(bez, at_start):
    """Plan direction a curve leaves its start node in, or its end node in."""
    pts = [np.array(p, float)[[0, 2]] for p in bez]
    if not at_start:
        pts = pts[::-1]
    for q in pts[1:]:
        d = q - pts[0]
        if math.hypot(*d) > 1e-3:
            return d
    return np.zeros(2)


def plan_len(P):
    return float(np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2])).sum())


def to_polyline(p, P):
    """Plan distance from point p (x, y, z) to the polyline P, and the height between them
    at the nearest point."""
    a, b = P[:-1][:, [0, 2]], P[1:][:, [0, 2]]
    d = b - a
    L2 = (d ** 2).sum(axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        t = np.clip(np.where(L2 > 0, ((p[[0, 2]] - a) * d).sum(axis=1) / L2, 0), 0, 1)
    q = a + t[:, None] * d
    dist = np.hypot(q[:, 0] - p[0], q[:, 1] - p[2])
    k = int(np.argmin(dist))
    y = P[k][1] + t[k] * (P[k + 1][1] - P[k][1])
    return float(dist[k]), float(abs(y - p[1]))


def network_reach(start, by_node, seg_len, limit):
    """The segments that can be reached from a node within limit metres along the network,
    and the nodes reached with their distances."""
    best, seen, todo = {start: 0.0}, set(), [(0.0, start)]
    while todo:
        d, n = heapq.heappop(todo)
        if d > best.get(n, math.inf):
            continue
        for s in by_node[n]:
            seen.add(s["id"])
            m = s["b"] if s["a"] == n else s["a"]
            dm = d + seg_len[s["id"]]
            if dm <= limit and dm < best.get(m, math.inf):
                best[m] = dm
                heapq.heappush(todo, (dm, m))
    return seen, best


def is_rail(prefab):
    return "Train" in (prefab or "") or "Track" in (prefab or "")


def breaks(dump, segs, samples, grid, the_map=None):
    """Places where the network comes apart. A gap is a dead end that stops just short of
    another dead end or of another piece without being joined to it. An island is a group of
    road pieces, or of rail pieces, joined to nothing else. A torn join looks fine from the
    air but stops all traffic through it, and none of the other checks see it."""
    problems = []
    nodes = {n["id"]: n for n in dump["nodes"]}
    # joins come from every segment the dump lists, even one without a curve
    by_node = defaultdict(list)
    for s in dump["segments"]:
        by_node[s["a"]].append(s); by_node[s["b"]].append(s)
    seg_len = {}
    for s in dump["segments"]:
        if s["id"] in samples:
            seg_len[s["id"]] = plan_len(samples[s["id"]])
        else:
            pa, pb = nodes.get(s["a"], {}).get("pos"), nodes.get(s["b"], {}).get("pos")
            seg_len[s["id"]] = math.hypot(pa[0] - pb[0], pa[2] - pb[2]) if pa and pb else 0.0
    byid = {s["id"]: s for s in segs}
    conn = lambda s: "Connection" in (s["prefab"] or "")
    osm = checks_extra.osm_net(the_map) if the_map is not None else None
    scale = the_map.scale if the_map is not None else 1.0
    real_ends = 0
    edge_ends = road_rail = 0

    def edge_end(p, q, s, t, d):
        """A dead end at the map edge, where the build stops every line EDGE_CUT short for the
        user to drag on to an outside connection, beside another line that also reaches the edge
        there, clear of it in the game: the real roads meet or cross at or beyond the edge, which
        the build leaves out on purpose (Hutt Road and its one-way link 14 m apart, and SH2's
        bridge over the other carriageway 8 m up, at the 1.5x map's north edge). A dead end
        running into the other line still counts."""
        import corners
        if not (checks_extra.at_edge(p) and checks_extra.at_edge(q)):
            return False
        return not (d < corners.half_width(t["prefab"]) and collide(s["prefab"], p[1], t["prefab"], q[1]))

    def where(nid, s):
        """A node's place (x, y, z), from the node, or failing that the end of its segment."""
        p = nodes[nid]["pos"] if nid in nodes else (s["bez"][0] if s["a"] == nid else s["bez"][3])
        return np.array(p, float)

    def near_cells(p):
        cx, cz = int(p[0] // CELL), int(p[2] // CELL)
        return [(cx + dx, cz + dz) for dx in (-1, 0, 1) for dz in (-1, 0, 1)]

    # dead ends are nodes with one segment. The motorways stop 40 m short of the map edge on
    # purpose, but nothing else is near them there, so they raise nothing.
    # every road lies within BARE_STUB of the map edge: the bare version's stubs
    bare_stubs = _bare_stubs([s for s in dump["segments"] if not is_rail(s["prefab"])
                              and "Untouchable" not in (s.get("flags") or "")], samples)
    stub_ends = 0
    ends = {n: ss[0] for n, ss in by_node.items()
            if len(ss) == 1 and ss[0]["id"] in byid and not conn(ss[0])}
    endpos = {n: where(n, s) for n, s in ends.items()}
    end_grid = defaultdict(list)
    for n, p in endpos.items():
        end_grid[(int(p[0] // CELL), int(p[2] // CELL))].append(n)

    for n, s in ends.items():
        p = endpos[n]
        # what the dead end is already joined to: anything within JOINED metres along the
        # network, so the pieces at a junction just behind a short stub don't count
        joined, reach = network_reach(n, by_node, seg_len, JOINED)
        # two dead ends facing each other across a small gap (each pair once)
        for c in near_cells(p):
            for m in end_grid.get(c, ()):
                if m <= n or m in reach:
                    continue
                d = float(np.hypot(*(endpos[m] - p)[[0, 2]]))
                if d < GAP_ENDS:
                    q = (p + endpos[m]) / 2
                    if is_rail(s["prefab"]) != is_rail(ends[m]["prefab"]):
                        road_rail += 1     # a road and a railway never join end to end
                        continue
                    if edge_end(p, endpos[m], s, ends[m], d):
                        edge_ends += 1
                        continue
                    # the inner ends of the bare version's stubs, where the user carries the roads
                    # on: two carriageways cut at the same distance stop side by side by design
                    if bare_stubs and not is_rail(s["prefab"]):
                        stub_ends += 1
                        continue
                    if not checks_extra.judge_gap(osm, p, endpos[m], s, ends[m], p[1], endpos[m][1], d, ends=True):
                        real_ends += 1
                        continue
                    problems.append({"type": "gap", "x": float(q[0]), "z": float(q[2]), "apart": round(d, 1),
                                     "height": round(float(abs(endpos[m][1] - p[1])), 1),
                                     "pieces": [s["prefab"], ends[m]["prefab"]], "segments": [s["id"], ends[m]["id"]]})
        # a dead end that stops just short of the side of another piece, in plan, whatever
        # the heights: a stub left metres under its ramp is as broken as one beside it
        cand, torn, far = set(), [], None
        for c in near_cells(p):
            cand |= grid.get(c, set())
        for sid in sorted(cand - joined):
            t = byid[sid]
            if conn(t):
                continue
            d, h = to_polyline(p, samples[sid])
            if d < GAP_SIDE:
                P_ = samples[sid]
                k_ = int(np.argmin(np.hypot(P_[:, 0] - p[0], P_[:, 2] - p[2])))
                if edge_end(p, P_[k_], s, t, d):
                    edge_ends += 1
                    continue
                if not checks_extra.judge_gap(osm, p, P_[k_], s, t, p[1], P_[k_][1], d):
                    real_ends += 1
                    continue
                problems.append({"type": "gap", "x": float(p[0]), "z": float(p[2]), "apart": round(d, 1),
                                 "height": round(h, 1),
                                 "pieces": [s["prefab"], t["prefab"]], "segments": [s["id"], sid]})
            elif (d < GAP_TORN * scale and osm is not None and osm.ok and is_rail(s["prefab"]) == is_rail(t["prefab"])
                  and not checks_extra.at_edge(p)):
                # further off, but the real roads the two copy meet beside the dead end. Not at
                # the map edge, where every line is cut short of the joins beyond it
                P_ = samples[sid]
                k_ = int(np.argmin(np.hypot(P_[:, 0] - p[0], P_[:, 2] - p[2])))
                if checks_extra.torn_join(osm, p, P_[k_], GAP_TORN):
                    if far is None:
                        far = network_reach(n, by_node, seg_len, GAP_TORN_ROUND * scale)[0]
                    if sid in far:
                        continue
                    torn.append({"type": "gap", "x": float(p[0]), "z": float(p[2]), "apart": round(d, 1),
                                 "height": round(h, 1), "why": "the real roads join here",
                                 "pieces": [s["prefab"], t["prefab"]], "segments": [s["id"], sid]})
        # one report for a torn dead end, against the nearest piece it should have joined
        if torn:
            problems.append(min(torn, key=lambda g: g["apart"]))

    if real_ends:
        print(f"  dead ends that copy a real road end under or over another line (not counted): {real_ends}")
    if edge_ends:
        print(f"  dead ends at the map edge beside another line that reaches it, clear of it (not counted): {edge_ends}")
    if road_rail:
        print(f"  a road's dead end near a railway's (they never join end to end; not counted): {road_rail}")
    # islands, with road and rail kept apart, since a level crossing joins a road and a
    # railway at a node without letting either onto the other
    edge_islands = stub_islands = building_islands = 0
    # middles of the ordinary streets (not motorway, not a building's own), for a building's road
    street_pts = [samples[s["id"]][len(samples[s["id"]]) // 2][[0, 2]] for s in dump["segments"]
                  if s["id"] in samples and not is_rail(s["prefab"]) and "Untouchable" not in (s.get("flags") or "")
                  and not any(w in s["prefab"] for w in ("Highway", "Ramp", "Connection"))]
    for rail in (False, True):
        group = [s for s in dump["segments"] if is_rail(s["prefab"]) == rail]
        parent = {}

        def find(x):
            parent.setdefault(x, x)
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x
        for s in group:
            parent[find(s["a"])] = find(s["b"])
        parts = defaultdict(list)
        for s in group:
            parts[find(s["a"])].append(s)
        if len(parts) < 2:
            continue
        size = {k: sum(seg_len[s["id"]] for s in v) for k, v in parts.items()}
        biggest = max(size, key=size.get)
        reach = checks_extra.osm_reach(the_map) if (the_map is not None and not rail) else None
        main_groups = None
        for k, v in parts.items():
            mids = np.array([samples[s["id"]][len(samples[s["id"]]) // 2] for s in v if s["id"] in samples])
            if k == biggest or not len(mids):
                continue
            # a group of streets that runs off the map edge and that the real roads open to cars
            # join to the rest only beyond the edge: the build keeps such groups on purpose
            # (make_networks' islands), and the user's outside connection at the edge joins them.
            # Listed, not counted. One the real roads join inside the map still counts.
            if reach is not None and reach.ok and any(checks_extra.at_edge(where(n_, s_)) for s_ in v
                                                      for n_ in (s_["a"], s_["b"]) if len(by_node[n_]) == 1):
                if main_groups is None:
                    main_groups = reach.groups(np.concatenate([samples[s_["id"]][:, [0, 2]] for s_ in parts[biggest]
                                                               if s_["id"] in samples]))
                own = reach.groups(np.concatenate([samples[s_["id"]][:, [0, 2]] for s_ in v if s_["id"] in samples]))
                if not (own & main_groups):
                    edge_islands += 1
                    continue
            # the bare version keeps of the roads only short stubs at the map edge, each joined to the
            # rest only through its outside connection (make_networks.edge_only): when every road lies
            # within BARE_STUB of the edge, the stubs are apart by design. Listed, not counted.
            if bare_stubs and not rail:
                stub_islands += 1
                continue
            # a building's own road (a harbour's Harbor Road and its cargo track) with no street within
            # BUILDING_REACH to join: nothing the build could join it to (the bare version, a harbour
            # beyond the streets of a smaller version). Listed, not counted; with a street near, it counts.
            if all("Untouchable" in (s_.get("flags") or "") for s_ in v):
                pts = mids[:, [0, 2]]
                if not any(np.hypot(*(np.asarray(q) - pts).T).min() < BUILDING_REACH for q in street_pts):
                    building_islands += 1
                    continue
            # place it at the middle of whichever piece lies nearest the group's centre
            c = mids[:, [0, 2]].mean(axis=0)
            u = int(np.argmin(np.hypot(mids[:, 0] - c[0], mids[:, 2] - c[1])))
            problems.append({"type": "island", "x": float(mids[u][0]), "z": float(mids[u][2]),
                             "length": round(size[k]), "pieces": sorted({s["prefab"] for s in v}),
                             "segments": sorted(s["id"] for s in v)})
    if edge_islands:
        print(f"  groups of road that run off the map edge and meet the rest only beyond it, as the real "
              f"roads do (not counted): {edge_islands}")
    if stub_ends:
        print(f"  the bare version's stubs stopping side by side, where the user carries them on (not counted): {stub_ends}")
    if stub_islands:
        print(f"  the bare version's road stubs at the map edge, each joined only through its outside "
              f"connection (not counted): {stub_islands}")
    if building_islands:
        print(f"  a building's own road with no street within {BUILDING_REACH:.0f} m to join (not counted): "
              f"{building_islands}")
    return problems


def pavement(prefab):
    """m_pavementWidth of a piece (PAVEMENT), by its full name, else its ground piece's."""
    return PAVEMENT.get(prefab, PAVEMENT.get(base_name(prefab), 3.0))


def node_priority(s, outside_node):
    """The game's GetNodeInfoPriority for segment s (see NO_PILLAR above), and whether that
    piece stands a pillar at its nodes."""
    import corners
    hw, k, rail = corners.half_width(s["prefab"]), kind_of(s["prefab"]), is_rail(s["prefab"])
    if k == "ground":
        return hw + (11000 if rail else 1000), False
    if k == "slope":
        return hw + (9000 if rail else 100), False
    if k == "tunnel":
        return hw + (10000 if rail else 200), False
    pillar = s["prefab"] not in NO_PILLAR
    if rail and outside_node:
        return hw + 2000, pillar
    return (hw if pillar else hw - 1000), pillar


def lower_neighbours(segs, samples, nodes, ground):
    """Pillars in the lanes of a piece under an elevated one.

    The game stands a pillar at a node when the node's winning piece (node_priority) is an
    elevated or bridge piece with a pillar, whatever the node's height, and the bridge mod's
    one-step build never has one cancelled. A pillar counts where its middle is closer than
    PILLAR_HALF to the running lanes (m_halfWidth - m_pavementWidth from the centre line) of a
    ground, slope or elevated piece at least PILLAR_UNDER under the node that the node isn't on.
    Vehicles drive through buildings, so it blocks nothing, but a column in a road's lanes looks
    broken and no real road has one. A pillar that reaches only the pavement or verge (real piers
    stand there), or one over a tunnel, is listed and not counted. (Floating, which this used to
    find from the plan alone, is city_floating's now.)"""
    import corners
    from scipy.spatial import cKDTree
    problems = []
    skip = lambda s: "Connection" in (s["prefab"] or "")
    kinds = [kind_of(s["prefab"]) for s in segs]
    under_ids = [i for i, s in enumerate(segs) if not skip(s)]
    if not under_ids:
        return problems
    UP = np.concatenate([samples[segs[i]["id"]][:-1] for i in under_ids])
    UQ = np.concatenate([samples[segs[i]["id"]][1:] for i in under_ids])
    UO = np.concatenate([np.full(len(samples[segs[i]["id"]]) - 1, i) for i in under_ids])
    mid_tree = cKDTree(((UP + UQ) / 2)[:, [0, 2]])
    hw = np.array([corners.half_width(s["prefab"]) for s in segs], float)
    lanes = np.array([corners.half_width(s["prefab"]) - pavement(s["prefab"]) for s in segs], float)
    reach = float(hw.max()) + PILLAR_HALF + STEP
    at_node = defaultdict(list)
    for i, s in enumerate(segs):
        at_node[s["a"]].append(i); at_node[s["b"]].append(i)
    listed = {"pavement": 0, "tunnel": 0}
    for nid, own in at_node.items():
        n = nodes.get(nid)
        if n is None or any(skip(segs[i]) for i in own) or "Outside" in (n.get("flags") or ""):
            continue
        best_p, winner = -math.inf, None
        for i in own:
            pr, pillar = node_priority(segs[i], False)
            if pr > best_p:
                best_p, winner = pr, (i, pillar)
        if winner is None or kinds[winner[0]] != "elevated" or not winner[1]:
            continue
        p = np.array(n["pos"], float)
        hit = None
        for k in mid_tree.query_ball_point([p[0], p[2]], reach):
            t = UO[k]
            if nid in (segs[t]["a"], segs[t]["b"]):
                continue
            a, b = UP[k], UQ[k]
            d2 = b[[0, 2]] - a[[0, 2]]
            L2 = float((d2 ** 2).sum())
            f = 0.0 if L2 < 1e-9 else min(1.0, max(0.0, float(((p[[0, 2]] - a[[0, 2]]) * d2).sum() / L2)))
            q = a + f * (b - a)
            d = float(math.hypot(q[0] - p[0], q[2] - p[2]))
            dy = float(p[1] - q[1])
            if dy < PILLAR_UNDER or d >= hw[t] + PILLAR_HALF:
                continue
            what = ("tunnel" if kinds[t] == "tunnel" else
                    "lanes" if d < lanes[t] + PILLAR_HALF else "pavement")
            rank = {"lanes": 0, "pavement": 1, "tunnel": 2}[what]
            if hit is None or (rank, d) < (hit[0], hit[1]):
                hit = (rank, d, dy, t, what)
        if hit is None:
            continue
        rank, d, dy, t, what = hit
        if what != "lanes":
            listed[what] += 1
            continue
        problems.append({"type": "pillar", "x": float(p[0]), "z": float(p[2]), "apart": round(d, 1),
                         "drop": round(dy, 1),
                         "pieces": sorted({segs[i]["prefab"] for i in own} | {segs[t]["prefab"]}),
                         "segments": sorted({segs[i]["id"] for i in own} | {segs[t]["id"]})})
    print(f"  pillars only in a lower piece's pavement or verge, as real piers stand (not counted): "
          f"{listed['pavement']}; over a tunnel (not counted): {listed['tunnel']}")
    return problems


def slope_line(P):
    """The height the game levels the land to along a slope piece P (see slope_test)."""
    t = np.linspace(0, 1, len(P))
    sm = 3 * t * t - 2 * t * t * t
    road = P[0, 1] + (P[-1, 1] - P[0, 1]) * sm
    return np.where(t >= SLOPE_FROM, road + SLOPE_TOP * (1 - sm), road + 0.75 * SLOPE_TOP)


def slope_test(P, G, mouth_up=0.0):
    """check_net's slope test for a slope piece P over ground G, with its start node (the mouth)
    raised by mouth_up and its open end kept: the mouth's depth under the ground and how far the
    line the game levels to stands over the land at most. The game levels the land along a slope
    from SLOPE_TOP over the road at its start node to the road at its end node."""
    y0 = P[0, 1] + mouth_up
    t = np.linspace(0, 1, len(P))
    sm = 3 * t * t - 2 * t * t * t
    road = y0 + (P[-1, 1] - y0) * sm
    line = np.where(t >= SLOPE_FROM, road + SLOPE_TOP * (1 - sm), road + 0.75 * SLOPE_TOP)
    return float(G[0] - y0), float((line - G).max())


def real_climb(ref, P, rail, within):
    """The real surface at a piece's two ends (the nearest real line running the same way within
    `within`), or None where either end has none."""
    T = np.gradient(P[:, [0, 2]], axis=0)
    out = []
    for k in (0, -1):
        j = ref.aligned(P[k, 0], P[k, 2], T[k, 0], T[k, 1], rail, within)[0]
        if j < 0 or not np.isfinite(ref.surface[j]):
            return None
        out.append(float(ref.surface[j]))
    return out


def collision_range(prefab, y, top=None):
    """A piece's (bottom, top, collision type) in the game's collision test at height y. top,
    for a slope piece, is the height the game levels the land to there (slope_line), which is
    the top of what the piece takes up: SLOPE_TOP over the road only at its mouth."""
    k, base = kind_of(prefab), base_name(prefab)
    if k == "ground":
        return y, y + 5.0, "terrain"
    if k == "slope":
        return y - 1.0, (y + 12.0 if top is None else top), "terrain"
    if k == "tunnel":
        return y - 1.0, y + 5.0, "underground"
    lo = -3.0 if base in LOW_ELEVATED else -2.0
    return y + lo, y + TALL_BRIDGE.get(prefab, 5.0), "elevated"


def collide(pa, ya, pb, yb, top_a=None, top_b=None):
    """Whether two pieces at heights ya and yb collide by the game's collision types
    (ItemClass.CheckCollisionType), taken at the height of each where they meet. The game's
    NetSegment.OverlapQuad uses each segment's whole-curve lowest and highest point with
    m_minHeight and m_maxHeight, so it is stricter on sloping decks; that matters only for
    upgrades in the game, since the mod's CreateSegment skips collision. ya and yb may be arrays
    (broadcast together). top_a and top_b, where a piece is a slope, are the height the game
    levels the land to along it at the same places (slope_line). With them a ground piece
    does not collide with a slope piece it stands over: one at or above the levelled line and a
    ground piece's own 5 m above the slope's road is on the land over the tunnel mouth, not in
    the cutting (Tasman Street 16.7 m over the Arras Tunnel's slope, SH1 15 m over the
    Johnsonville ramps' mouths). Whether the cutting takes the land from under it is the
    floating check's question. Without them a slope takes up 12 m over its whole length and
    two terrain pieces always collide, as before."""
    a0, a1, ta = collision_range(pa, ya, top_a)
    b0, b1, tb = collision_range(pb, yb, top_b)
    if ta == tb == "terrain":
        ka, kb = kind_of(pa), kind_of(pb)
        if ka == "slope" and kb == "ground" and top_a is not None:
            return ~((np.asarray(yb) >= a1) & (np.asarray(yb) - np.asarray(ya) >= 5.0))
        if kb == "slope" and ka == "ground" and top_b is not None:
            return ~((np.asarray(ya) >= b1) & (np.asarray(ya) - np.asarray(yb) >= 5.0))
        return np.ones(np.broadcast(np.asarray(ya), np.asarray(yb)).shape, bool) if np.ndim(ya) or np.ndim(yb) else True
    if ta == tb:
        return (a0 <= b1) & (b0 <= a1)
    if "terrain" in (ta, tb):
        (o0, o1, to), (g0, g1, _) = ((a0, a1, ta), (b0, b1, tb)) if tb == "terrain" else ((b0, b1, tb), (a0, a1, ta))
        return o0 <= g1 if to == "elevated" else g0 <= o1
    # elevated against underground: the elevated piece's bottom no higher than the tunnel's top
    (e0, _), (_, u1) = ((a0, a1), (b0, b1)) if ta == "elevated" else ((b0, b1), (a0, a1))
    return e0 <= u1


def real_spacing(ref, pa, ta, ra, pb, tb, rb):
    """The real lines two built points copy (the nearest running their way within
    REAL_OVERLAP_NEAR): the real spacing (from A's real point to B's real way) and the real
    height of A's over B's; None where either has none. The two are always different real ways
    (RealRef.aligned_pair): both snapping to one way gave a real spacing of about 0, which let
    any overlap through."""
    ja, jb = ref.aligned_pair(pa[[0, 2]], ta, ra, pa[1], pb[[0, 2]], tb, rb, pb[1], REAL_OVERLAP_NEAR)
    if ja < 0 or jb < 0 or not (np.isfinite(ref.surface[ja]) and np.isfinite(ref.surface[jb])):
        return None
    w = ref.ways[ref.way[jb]]
    gap = float(np.min(np.hypot(w["x"] - ref.x[ja], w["z"] - ref.z[ja])))
    return gap, float(ref.surface[ja] - ref.surface[jb])


def real_crossing(ref, x, z, A, ta, ya, B, tb, yb):
    """The real height between two crossing lines at a built crossing (x, z): the surfaces of the
    nearest real lines running along each piece (tangents ta, tb) within REAL_CROSS, from two
    different real ways (RealRef.aligned_pair, which searches one again among the other ways
    where both snap to one); None if there are not two."""
    p = np.array([x, z])
    ja, jb = ref.aligned_pair(p, ta, is_rail(A["prefab"]), ya, p, tb, is_rail(B["prefab"]), yb, REAL_CROSS)
    if ja < 0 or jb < 0:
        return None
    if not (np.isfinite(ref.surface[ja]) and np.isfinite(ref.surface[jb])):
        return None
    return float(ref.surface[ja] - ref.surface[jb])


def longest_run(mask):
    """The first and last index of the longest run of True in mask, or None."""
    best, start = None, None
    for k, m in enumerate(list(mask) + [False]):
        if m and start is None:
            start = k
        elif not m and start is not None:
            if best is None or k - start > best[1] - best[0] + 1:
                best = (start, k - 1)
            start = None
    return best


def really(r):
    """check_ground.real_at's (class, built minus real surface) as a short text, or None."""
    return None if r is None else f"{r[0]} {r[1]:+.1f} m"


def cause_off(sim, sid, x, z, ref):
    """How far the line that set the simulated ground under a floating piece at (x, z) is above
    (+) or below (-) its own real surface: the piece or node check_ground.cause_of names, its
    height at its point nearest (x, z) against the real line of its mode running its way within
    STEEP_MATCH there. None where it is the land, the piece itself, or no real line is found."""
    import check_ground as cg
    import terrain_sim as ts
    tnet, fin = sim["net"], sim["final"]
    i, j = int(math.floor(x / 16 + 540)), int(math.floor(z / 16 + 540))
    cells = [(jj, ii) for jj in (j, j + 1) for ii in (i, i + 1) if 0 <= jj < ts.R and 0 <= ii < ts.R]
    jj, ii = min(cells, key=lambda c: fin[c])
    q = int(sim["pmax_src"][jj, ii])
    if q < 0 or ref is None or ref.tree is None:
        return None
    what, r = sim["quads"][3][q]
    if what == "seg":
        if r == sid:
            return None
        t = tnet.segs[r]
        A, B = tnet.nodes[t["a"]]["pos"], tnet.nodes[t["b"]]["pos"]
        Q = ts.bez_pos(ts.make_bez(A, t["sd"], B, t["ed"]), np.linspace(0, 1, 65))
        k = int(np.argmin(np.hypot(Q[:, 0] - x, Q[:, 2] - z)))
        d = Q[min(k + 1, 64)] - Q[max(k - 1, 0)]
        prefab, y, px, pz = t["prefab"], Q[k, 1], Q[k, 0], Q[k, 2]
        jr = ref.aligned(px, pz, d[0], d[2], base_name(prefab) == "Train Track", STEEP_MATCH)[0]
    else:
        n = tnet.nodes[r]
        prefab, (px, y, pz) = n["prefab"], n["pos"]
        jr = ref.near(px, pz, base_name(prefab) == "Train Track", STEEP_MATCH)[0]
    if jr < 0 or not np.isfinite(ref.surface[jr]):
        return None
    return float(y - ref.surface[jr])


def city_floating(dump, heightmap, the_map, editor=False):
    """Ground pieces hanging over the ground a city would show (terrain_sim.simulate with detail
    heights on every tile, which matches the city readings with correlation 0.990 to 0.995). Each
    ground piece's curve is walked every check_ground.STEP m, leaving out check_ground.SKIP m at
    each end; a piece counts when its road is more than FLOAT_COUNT over that ground for at least
    FLOAT_SAMPLES samples (or over FLOAT_NEAR for FLOAT_NEAR_RUN beside a line off its real surface,
    cause_off), at its worst sample: the hover ("up"), the run ("length"), what set the ground there
    ("cause", check_ground.cause_of) and the real road there ("really", check_ground.real_at: its class
    and built minus real surface), the last two as context only, since a real embankment or bridge
    doesn't excuse a road hanging over a void. Hovers of check_ground.FLOAT to FLOAT_COUNT, or
    shorter runs, are counted on a "not counted" line. editor also prints the Map Editor's figure
    (detail none), never counted. Needs the Move It files the dump was read from (load_xml)."""
    import check_ground as cg
    import terrain_sim as ts
    paths = list(dict.fromkeys(s["file"] for s in dump["segments"] if s.get("file")))
    if not paths:
        print("  floating: needs the Move It files to simulate the ground (not checked on a game dump)")
        return []
    hm = heightmap or HEIGHTMAP
    hm = hm if os.path.isabs(hm) else os.path.join(game.ROOT, hm)
    ids_cn = [s["id"] for s in dump["segments"]]

    def walk(detail):
        sim = ts.simulate(paths, hm, {"detail": detail}, with_risk=False)
        net = sim["net"]
        ids, P, dend, t, lens = cg.samples(net)
        up = P[:, 1] - cg.bilinear(sim["final"], P[:, 0], P[:, 2])
        return sim, net, ids, P, dend, lens, up

    sim, net, ids, P, dend, lens, up = walk("all")
    # terrain_sim reads the files in the same order; the names must match one for one too
    same = (len(net.segs) == len(ids_cn)
            and all(t["prefab"] == s["prefab"] for t, s in zip(net.segs, dump["segments"])))
    ref = checks_extra.real_ref(the_map)
    problems, listed, between = [], 0, 0
    inner = dend > cg.SKIP
    for sid in np.unique(ids[inner & (up > cg.FLOAT)]):
        k = np.nonzero(ids == sid)[0]
        u, m = up[k], inner[k]
        step = lens[k[0]] / max(len(k) - 1, 1)
        r = longest_run(m & (u > FLOAT_COUNT))
        why = None
        if r is not None and r[1] - r[0] + 1 >= FLOAT_SAMPLES:
            why = "over"
        else:
            # a lower hover over a longer stretch, where the line that set the ground under it is
            # off its own real surface: the void is the build's, not the simulation's error
            r = longest_run(m & (u > FLOAT_NEAR))
            if r is not None and (r[1] - r[0]) * step >= FLOAT_NEAR_RUN - 1e-6:
                w = r[0] + int(np.argmax(u[r[0]:r[1] + 1]))
                off = cause_off(sim, sid, P[k[w], 0], P[k[w], 2], ref)
                if off is not None and abs(off) > FLOAT_CAUSE_OFF:
                    why = f"set by a line {off:+.1f} m off its real surface"
        if why is None:
            listed += 1
            continue
        # The reading above is between the simulation's 16 m points, and beside a step it is
        # wrong (check_ground.fine_ground). So a piece it flags is read again on the 4 m ground
        # the city has, by the same test: under its centre line, and failing that under its
        # kerb ("edge": the road stands on the land but its side hangs over a lower piece's
        # band, which is the wall check's fault too, see check())
        seg = net.segs[sid]
        centre, kerb = cg.fine_hover(sim, P[k], corners.half_width(seg["prefab"]))
        for edge, u4 in ((None, centre), ("kerb", kerb)):
            if why == "over":
                r = longest_run(m & (u4 > FLOAT_COUNT))
                if r is not None and r[1] - r[0] + 1 >= FLOAT_SAMPLES:
                    break
            else:
                r = longest_run(m & (u4 > FLOAT_NEAR))
                if r is not None and (r[1] - r[0]) * step >= FLOAT_NEAR_RUN - 1e-6:
                    break
        else:
            between += 1
            continue
        w = r[0] + int(np.argmax(u4[r[0]:r[1] + 1]))
        x, y, z = P[k[w]]
        problems.append({"type": "floating", "x": float(x), "z": float(z), "up": round(float(u4[w]), 1),
                         "length": round(float((r[1] - r[0]) * step), 1), "cause": cg.cause_of(sim, sid, x, z),
                         **({"why": why} if why != "over" else {}), **({"edge": edge} if edge else {}),
                         "really": really(cg.real_at(x, z, y, the_map=the_map)), "pieces": [seg["prefab"]],
                         "segments": [ids_cn[sid]] if same else []})
    print(f"  floating {cg.FLOAT:g}-{FLOAT_COUNT:g} m, or over it for fewer than {FLOAT_SAMPLES} samples in a row; less "
          f"than {FLOAT_NEAR:g} m for {FLOAT_NEAR_RUN:g} m where the line under it is off its real surface (not counted): {listed}")
    print(f"  floating only between the heightmap's 16 m points, on the ground at the city's 4 m points (not counted): {between}")
    if editor:
        _, _, eids, _, edend, _, eup = walk("none")
        n = len(np.unique(eids[(edend > cg.SKIP) & (eup > FLOAT_COUNT)]))
        print(f"  floating over {FLOAT_COUNT:g} m on the Map Editor's ground (not counted): {n} pieces")
    return problems


def swallowed(dump, segs):
    """Pieces the game's junctions have eaten, from the lanes in a game dump. At a junction
    the game cuts each piece back to make room for the junction itself. Where a piece is
    shorter than the two cut-backs together, its lanes are drawn only a metre or two long, or
    run from a point past their own end back to one before their start, and the user sees
    grass or a dark wedge in place of road. The dump gives each lane's ends in the way traffic
    drives. Which way that should be along the piece is learnt from the healthy pieces: for
    each piece name, Invert flag and lane, the way most of its lanes run. A Move It file has no
    lanes, so this needs a dump."""
    lane_sets = [s for s in segs if s.get("lanes")]
    if not lane_sets:
        return []
    count = defaultdict(int)
    for s in dump["segments"]:
        count[s["a"]] += 1; count[s["b"]] += 1

    def spans(s):
        A, B = np.array(s["bez"][0], float)[[0, 2]], np.array(s["bez"][3], float)[[0, 2]]
        L = float(np.hypot(*(B - A)))
        if L < 1e-3:
            return L, []
        ch = (B - A) / L
        return L, [float(np.dot(np.array(ln[2:4], float) - np.array(ln[0:2], float), ch)) for ln in s["lanes"]]

    measured = [(s, *spans(s)) for s in lane_sets]
    # the usual way each lane runs, from lanes clearly longer than any cut-back could leave
    votes = defaultdict(float)
    for s, L, sp in measured:
        for k, v in enumerate(sp):
            if abs(v) > max(SWALLOW_SPAN, 0.5 * L):
                votes[(s["prefab"], "Invert" in s["flags"], k)] += np.sign(v)
    problems, tight = [], 0
    for s, L, sp in measured:
        if not sp or (count[s["a"]] < 3 and count[s["b"]] < 3):
            continue    # only a junction cuts a piece back far enough to eat it
        signed = []
        for k, v in enumerate(sp):
            way = np.sign(votes.get((s["prefab"], "Invert" in s["flags"], k), 0.0))
            signed.append(v * way if way else abs(v))
        least = min(signed)
        if SWALLOW_COUNT <= least < SWALLOW_SPAN:
            tight += 1
        elif least < SWALLOW_COUNT:
            m = bezier(s["bez"], 3)[1]
            problems.append({"type": "swallowed", "x": float(m[0]), "z": float(m[2]), "span": round(float(least), 1),
                             "length": round(L, 1), "pieces": [s["prefab"]], "segments": [s["id"]]})
    print(f"  pieces with lanes {SWALLOW_COUNT:g} to {SWALLOW_SPAN:g} m long, still drawn forward (not counted): {tight}")
    return problems


def corner_faults(dump, segs, node_cut=None):
    """Faults from the game's corner rule (corners.py, review/game_rules/junctions.md): at each
    Junction or Bend node the game cuts every piece back to where its edge meets its
    neighbour's, plus 2 m, and at least the piece's minimum corner offset.
      short    the cuts at a piece's two ends leave less than 2 m of it, so its lanes are a
               stub or run backwards and the game shows a black triangle
      longcut  a piece is cut back more than 70 m, or would be if it were long enough (a
               piece its neighbour swallows whole, from the angle between them): a merge so
               shallow that the junction is drawn as one long stretched mesh, level at the
               node's height
    The node types come from the dump's flags where it has them, otherwise from the rule.
    node_cut, a dict, gets the longest cut at each node."""
    import corners
    kind = {}
    for n in dump["nodes"]:
        f = (n.get("flags") or "").replace(",", " ").split()
        for k in ("Junction", "Bend", "Middle", "End"):
            if k in f:
                kind[n["id"]] = k
        if kind.get(n["id"]) == "Bend" and ("AsymForward" in f or "AsymBackward" in f):
            kind[n["id"]] = "Asym"
    xml = any("file" in s for s in segs)
    use = []
    for s in segs:
        if "Connection" in (s["prefab"] or ""):
            continue
        t = dict(s)
        t["invert"] = s.get("invert", "Invert" in (s.get("flags") or ""))
        if xml:
            t["halfWidth"] = corners.half_width(s["prefab"])   # the game's own width for each version
        use.append(t)
    res, kinds = corners.analyse({}, use, kind if not xml else None)
    if node_cut is not None:
        for t in use:
            r = res[t["id"]]
            # a piece its neighbour swallows whole can't show its cut: take the estimate
            node_cut[t["a"]] = max(node_cut.get(t["a"], 0.0), max(r["cut_a"]), r.get("whole_a", 0.0))
            node_cut[t["b"]] = max(node_cut.get(t["b"], 0.0), max(r["cut_b"]), r.get("whole_b", 0.0))
    problems = []
    byid = {s["id"]: s for s in use}
    meet = defaultdict(int)
    for t in use:
        meet[t["a"]] += 1; meet[t["b"]] += 1
    tight = plain = 0
    for sid, left, ca, cb in corners.short_pieces(res):
        if left >= short_limit(byid[sid]["prefab"]):
            tight += 1
            continue
        s = byid[sid]
        if meet[s["a"]] < 3 and meet[s["b"]] < 3:
            # only a junction of three or more draws a mesh of its own over a piece it eats. A
            # node where two pieces meet is cut like one where the piece changes (ground to
            # elevated, Basic Road to Small 4 Lane Road: a "Junction" in the game, 10 m each
            # way), but the game draws only a crossing there and the road runs on whole
            # (Buckingham Street and Maldive Street, true scale residential, 8 December 2026).
            # swallowed(), which reads the game's own lanes, has always left these out
            plain += 1
            continue
        m = bezier(s["bez"], 3)[1]
        problems.append({"type": "short", "x": float(m[0]), "z": float(m[2]), "span": round(float(left), 1),
                         "length": round(res[sid]["len"], 1), "cut": round(max(ca, cb), 1),
                         "pieces": [s["prefab"]], "segments": [sid]})
    print(f"  short pieces {SHORT_COUNT:g} to {corners.SPAN:g} m long (not ramps), still drawn (not counted): {tight}")
    print(f"  short pieces between nodes of two pieces, where no junction is drawn over them (not counted): {plain}")
    for sid, r in res.items():
        s = byid[sid]
        for at_a in (True, False):
            c = max(r["cut_a"] if at_a else r["cut_b"])
            # a piece its neighbour swallows whole can't show the cut; take the estimate from
            # the angle between them, which is what a longer piece would get
            c = max(c, r.get("whole_a" if at_a else "whole_b", 0.0))
            if c <= corners.LONG_CUT:
                continue
            node = s["a"] if at_a else s["b"]
            p = s["bez"][0] if at_a else s["bez"][3]
            # the shallowest angle this piece makes with another piece at the node
            d0 = end_dir(s["bez"], at_a)
            least = 180.0
            for t in use:
                if t is s or node not in (t["a"], t["b"]):
                    continue
                least = min(least, angle(d0, end_dir(t["bez"], t["a"] == node)))
            pa, pb = s["bez"][0], s["bez"][3]
            problems.append({"type": "longcut", "x": float(p[0]), "z": float(p[2]), "cut": round(c, 1),
                             "node": node, "real_cut": round(min(max(r["cut_a"] if at_a else r["cut_b"]), r["len"]), 1),
                             "span": round(corners.span(r), 1), "dy": round(abs(pb[1] - pa[1]), 2),
                             "len": round(r["len"], 1),
                             "theta": round(least, 1), "pieces": [s["prefab"]], "segments": [sid]})
    return problems


def map_of(heightmap=None, the_map=None):
    """The map a check is for: the_map (a maps.Map or its name) if given, otherwise the map whose
    folder the heightmap sits in (true scale for a heightmap anywhere else)."""
    if isinstance(the_map, maps.Map):
        return the_map
    if the_map:
        return maps.get(the_map)
    path = heightmap or HEIGHTMAP
    return maps.for_path(path if os.path.isabs(path) else os.path.join(game.ROOT, path))


CHECK_WORKERS = 3   # processes for the check's slowest parts (city_floating, corner_faults, and
                    # checks_extra's short_pieces and walls); CHECK_WORKERS=0 in the environment
                    # runs them all here, one after another


def _quietly(fn, *args):
    """fn(*args) in a worker process: (its result, what it printed), so the parent can print
    that where the part would have printed it."""
    import contextlib, io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        out = fn(*args)
    return out, buf.getvalue()


def _corner_part(dump, segs):
    node_cut = {}
    probs = corner_faults(dump, segs, node_cut)
    return probs, node_cut


class _Now:
    """A part run here, when there are no worker processes: result() as a future gives it."""
    def __init__(self, fn, *args):
        self.fn, self.args = fn, args

    def result(self):
        return _quietly(self.fn, *self.args)


def _parts_pool():
    n = int(os.environ.get("CHECK_WORKERS", CHECK_WORKERS))
    if n <= 0:
        return None
    from concurrent.futures import ProcessPoolExecutor
    return ProcessPoolExecutor(max_workers=n)


def _taken(future):
    out, said = future.result()
    if said:
        print(said, end="")
    return out


BARE_END = 25.0      # metres: an overlap this near a bare stub's inner dead end is the two stubs' rounded ends
BARE_STUB = 400.0    # metres: the bare version keeps 300 m of each road in from the edge (build_versions)


def _bare_stubs(roads, samples):
    """Whether there are roads and every one lies within BARE_STUB of the map edge: the bare
    version, whose roads are only stubs in from the edge (make_networks.edge_only), each joined
    to the others only through its outside connection."""
    pts = [samples[s["id"]] for s in roads if s["id"] in samples]
    if not pts:
        return False
    P = np.concatenate(pts)
    return bool((np.maximum(np.abs(P[:, 0]), np.abs(P[:, 2])) >= checks_extra.MAP_HALF - BARE_STUB).all())


def check(dump, heightmap=None, the_map=None, editor=False, raw=None):
    """The problems in a network (a dump, or load_xml's Move It files) on the heightmap given.
    the_map says which map it is (its scale sets the roundabout limits, and the real structure is
    moved onto it); without it the map is the one whose folder the heightmap is in. editor also
    prints the Map Editor's floating figure (never counted). raw, a list, gets every problem
    before those of one place are merged."""
    dump = roads_and_tracks(dump)
    the_map = map_of(heightmap, the_map)
    ring_len = RING_LEN * the_map.scale
    nodes = {n["id"]: n for n in dump["nodes"]}
    segs = [s for s in dump["segments"] if s.get("bez")]
    ground = ground_sampler(heightmap)
    build_reach(segs)
    samples = {}
    for s in segs:
        a, d = np.array(s["bez"][0]), np.array(s["bez"][3])
        n = max(3, int(np.hypot(*(d - a)[[0, 2]]) / STEP) + 2)
        samples[s["id"]] = bezier(s["bez"], n)
    # the ground under every sample, in one go
    allP = np.concatenate([samples[s["id"]] for s in segs]) if segs else np.zeros((0, 3))
    allG = ground(allP[:, 0], allP[:, 2]) if len(allP) else np.zeros(0)
    under, k = {}, 0
    for s in segs:
        m = len(samples[s["id"]]); under[s["id"]] = allG[k:k + m]; k += m
    byid = {s["id"]: s for s in segs}
    grid = defaultdict(set)
    for sid, P in samples.items():
        for x, _, z in P:
            grid[(int(x // CELL), int(z // CELL))].add(sid)
    pairs = set()
    for cell, ids in grid.items():
        near = set()
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                near |= grid.get((cell[0] + dx, cell[1] + dz), set())
        for i in ids:
            for j in near:
                if i < j:
                    pairs.add((i, j))

    # the slowest parts go to worker processes at once and are taken in the order they always
    # came, so the problems and what is printed are as when they ran one after another
    pool = _parts_pool()
    go = (lambda fn, *a: pool.submit(_quietly, fn, *a)) if pool else _Now
    city_f = go(city_floating, dump, heightmap or the_map.land, the_map, editor)
    corner_f = go(_corner_part, dump, segs)
    extra_f = go(checks_extra.slow_part, segs, nodes, samples, heightmap, the_map)
    problems = breaks(dump, segs, samples, grid, the_map)
    problems += lower_neighbours(segs, samples, nodes, ground)
    problems += _taken(city_f)
    problems += swallowed(dump, segs)
    probs_, node_cut = _taken(corner_f)
    problems += probs_
    ref = checks_extra.real_ref(the_map)    # the real roads (structure.json) and the LiDAR DEM
    listed = defaultdict(int)               # faults the real place has too: listed, not counted
    # the bare version's stubs: the inner dead ends of two carriageways cut side by side, whose
    # rounded ends meet until the user carries the roads on (BARE_END of either end: listed)
    deg_ = defaultdict(int)
    for s_ in dump["segments"]:
        deg_[s_["a"]] += 1; deg_[s_["b"]] += 1
    bare_ends = (np.array([s_["bez"][0 if deg_[s_["a"]] == 1 else 3] for s_ in segs if not is_rail(s_["prefab"])
                           and (deg_[s_["a"]] == 1 or deg_[s_["b"]] == 1)
                           and not checks_extra.at_edge(s_["bez"][0 if deg_[s_["a"]] == 1 else 3])], float).reshape(-1, 3)
                 if _bare_stubs([s_ for s_ in dump["segments"] if not is_rail(s_["prefab"])
                                 and "Untouchable" not in (s_.get("flags") or "")], samples) else np.zeros((0, 3)))
    # the line the game levels the land to along each slope piece, at its samples (collide)
    tops = {s["id"]: slope_line(samples[s["id"]]) for s in segs if kind_of(s["prefab"]) == "slope"}
    skip = lambda s: "Connection" in (s["prefab"] or "")   # the game's own links at the map edge
    rail_deg = defaultdict(int)
    for s_ in segs:
        if is_rail(s_["prefab"]):
            rail_deg[s_["a"]] += 1; rail_deg[s_["b"]] += 1
    for i, j in sorted(pairs):
        A, B = byid[i], byid[j]
        if skip(A) or skip(B):
            continue
        shared = {A["a"], A["b"]} & {B["a"], B["b"]}
        PA, PB = samples[i], samples[j]
        # crossings in plan
        crossed = False
        if not shared:
            for u, v, t, w in zip(*cross_all(PA, PB)):
                crossed = True
                ya = PA[u][1] + t * (PA[u + 1][1] - PA[u][1])
                yb = PB[v][1] + w * (PB[v + 1][1] - PB[v][1])
                top_a = tops[i][u] + t * (tops[i][u + 1] - tops[i][u]) if i in tops else None
                top_b = tops[j][v] + w * (tops[j][v + 1] - tops[j][v]) if j in tops else None
                if collide(A["prefab"], ya, B["prefab"], yb, top_a, top_b):
                    x = PA[u][0] + t * (PA[u + 1][0] - PA[u][0])
                    z = PA[u][2] + t * (PA[u + 1][2] - PA[u][2])
                    # as tight as the real crossing, with room left for the traffic under it
                    up, lo, dy = (A, B, ya - yb) if ya >= yb else (B, A, yb - ya)
                    real = real_crossing(ref, x, z, A, (PA[u + 1] - PA[u])[[0, 2]], ya, B, (PB[v + 1] - PB[v])[[0, 2]], yb)
                    head = dy + collision_range(up["prefab"], 0.0)[0]
                    if (real is not None and kind_of(up["prefab"]) != kind_of(lo["prefab"]) == "ground"
                            and abs(real) <= dy + 1.0 and head >= VEHICLE_HEAD):
                        listed["crossing"] += 1
                        continue
                    problems.append({"type": "crossing", "x": float(x), "z": float(z), "gap": round(float(abs(ya - yb)), 1),
                                     **({"real_gap": round(abs(real), 1)} if real is not None else {}),
                                     "pieces": [A["prefab"], B["prefab"]], "segments": [i, j]})
        # side by side
        if crossed:
            continue
        hwA, hwB = corners.half_width(A["prefab"]), corners.half_width(B["prefab"])
        sa, sb = (separate.SHOULDER.get(base_name(s_["prefab"]), 0.0) for s_ in (A, B))
        if sa > 0 and sb > 0:
            reach = (hwA - sa) + (hwB - sb)
        else:
            pa_, pb_ = sa or pavement(A["prefab"]), sb or pavement(B["prefab"])
            reach = max(hwA - pa_ + hwB, hwA + hwB - pb_)
        D = np.hypot(PA[:, None, 0] - PB[None, :, 0], PA[:, None, 2] - PB[None, :, 2])
        if D.min() > reach - OVERLAP_TOL:
            continue
        intr = reach - D
        coll = collide(A["prefab"], PA[:, 1][:, None], B["prefab"], PB[:, 1][None, :],
                       tops[i][:, None] if i in tops else None, tops[j][None, :] if j in tops else None)
        # inside the corner cut at a node the two share, the game merges them
        free_a, free_b = np.ones(len(PA), bool), np.ones(len(PB), bool)
        ga, gb = REACH_CACHE.get(A["id"]), REACH_CACHE.get(B["id"])
        for n in (ga & gb if ga is not None and gb is not None else ()):
            if n in nodes:
                q = nodes[n]["pos"]
                r_ = node_cut.get(n, 0.0) + CUT_PAD
                free_a &= np.hypot(PA[:, 0] - q[0], PA[:, 2] - q[2]) > r_
                free_b &= np.hypot(PB[:, 0] - q[0], PB[:, 2] - q[2]) > r_
        # two tracks near a set of points (a node where three or more tracks meet, at an end of
        # either) overlap until they have diverged, which the game draws as the points: not a
        # fault, even where the through line has another node inside that run (10 December 2026,
        # the cargo hub's link, seen in the game)
        if is_rail(A["prefab"]) and is_rail(B["prefab"]):
            for n in {e for e in (A["a"], A["b"], B["a"], B["b"]) if rail_deg[e] >= 3 and e in nodes}:
                q = nodes[n]["pos"]
                for P_, other, free in ((PA, PB, free_a), (PB, PA, free_b)):
                    first = np.hypot(P_[0, 0] - q[0], P_[0, 2] - q[2]) <= np.hypot(P_[-1, 0] - q[0], P_[-1, 2] - q[2])
                    order = range(len(P_)) if first else range(len(P_) - 1, -1, -1)
                    for k_ in order:
                        if np.hypot(P_[k_, 0] - q[0], P_[k_, 2] - q[2]) > POINTS_MAX:
                            break
                        if np.hypot(other[:, 0] - P_[k_, 0], other[:, 2] - P_[k_, 2]).min() >= reach - OVERLAP_TOL:
                            break
                        free[k_] = False
        close = (intr > OVERLAP_TOL) & coll & free_a[:, None] & free_b[None, :]
        if not close.any():
            continue
        keep = sorted(set(np.nonzero(close)[0]))
        if len(keep) * STEP >= 8:
            u, v = np.unravel_index(int(np.argmax(np.where(close, intr, -np.inf))), intr.shape)
            worst = float(intr[u, v])
            p = PA[keep[len(keep) // 2]]
            out = {"type": "overlap", "x": float(p[0]), "z": float(p[2]), "length": len(keep) * STEP,
                   "intrude": round(worst, 1), "pieces": [A["prefab"], B["prefab"]], "segments": [i, j]}
            ka, kb = kind_of(A["prefab"]), kind_of(B["prefab"])
            bdy0 = abs(float(PA[u, 1] - PB[v, 1]))
            # the edge-strip allowance is for edges lying side by side: two decks within a
            # deck's height of each other run through each other (Tinakori Road and the
            # Molesworth Street bridge, -3526,-174, 0.9 m apart), and two ground pieces with a
            # step between them can't both level the land (Chaytor Street and Raroa Crescent,
            # -5494,-1664, 3.1 m). A deck well over a ground road's edge keeps it
            # a street that passes under a deck at an angle, where the pair of pieces happens not
            # to cross in plan (the street's next piece does, or the deck's): the crossing rule
            # above, so listed where the real road goes under the real bridge at about that height (REAL_DY_TOL)
            # and the deck leaves VEHICLE_HEAD (the street under the motorway viaduct at
            # -1063,3499 on the 1.5x map, 8.4 m under the deck in the build as in the aerial)
            if {ka, kb} == {"elevated", "ground"}:
                up_is_a = ka == "elevated"
                ys = (PA[:, 1][:, None] - PB[:, 1][None, :]) * (1.0 if up_is_a else -1.0)
                dy_ = float(ys[close].min())
                tu = (PA[min(u + 1, len(PA) - 1)] - PA[max(u - 1, 0)])[[0, 2]]
                tv = (PB[min(v + 1, len(PB) - 1)] - PB[max(v - 1, 0)])[[0, 2]]
                turn = angle(tu, tv)
                # a deck over a ground road at the map edge, with head room: the real roads cross at or
                # beyond the edge, where the build stops both (SH2's bridge over the other carriageway,
                # 8 m up, at the 1.5x map's north edge; edge_end lists the same place for gaps)
                if (checks_extra.at_edge(p) and dy_ + collision_range((A if up_is_a else B)["prefab"], 0.0)[0] >= VEHICLE_HEAD):
                    listed["overlap"] += 1
                    continue
                if min(turn, 180.0 - turn) >= UNDER_ANGLE and dy_ + collision_range((A if up_is_a else B)["prefab"], 0.0)[0] >= VEHICLE_HEAD:
                    xm, zm = (PA[u, 0] + PB[v, 0]) / 2, (PA[u, 2] + PB[v, 2]) / 2
                    real = real_crossing(ref, xm, zm, A, tu, PA[u, 1], B, tv, PB[v, 1])
                    if real is not None and abs(abs(real) - float(ys[u, v])) <= REAL_DY_TOL:
                        listed["overlap"] += 1
                        continue
            if len(bare_ends) and np.hypot(bare_ends[:, 0] - p[0], bare_ends[:, 2] - p[2]).min() < BARE_END:
                listed["overlap"] += 1
                continue
            through = ((ka == kb == "elevated" and bdy0 < OVERLAP_DECK_DY)
                       or (ka == kb == "ground" and bdy0 > OVERLAP_SAME_DY))
            if ka == kb == "ground" and bdy0 > OVERLAP_SAME_DY and worst <= OVERLAP_REAL_MAX:
                # edges only, with a step between: the wall seen from above (see check())
                out["_step"] = True
            if worst <= OVERLAP_REAL_MAX and not through:
                # an edge-strip overlap: listed where the real roads are as close and at the
                # same heights, so the build copies them faithfully
                ta = (PA[min(u + 1, len(PA) - 1)] - PA[max(u - 1, 0)])[[0, 2]]
                tb = (PB[min(v + 1, len(PB) - 1)] - PB[max(v - 1, 0)])[[0, 2]]
                real = real_spacing(ref, PA[u], ta, is_rail(A["prefab"]), PB[v], tb, is_rail(B["prefab"]))
                bdy = float(PA[u, 1] - PB[v, 1])
                if real is not None:
                    gap, rdy = real
                    if D[u, v] >= gap - REAL_SPACING_TOL and abs(bdy - rdy) <= REAL_DY_TOL:
                        listed["overlap"] += 1
                        continue
                    out["real_apart"] = round(gap, 1)
                elif not (is_rail(A["prefab"]) or is_rail(B["prefab"])):
                    # structure.json has only the default build's roads, so two streets had no
                    # real spacing and their pavements touching always counted. For them the
                    # real lines are OpenStreetMap's and the real heights the LiDAR ground on
                    # those lines; listed where the build is at the real spacing (not just no
                    # closer: nothing says here that the two ways are two streets side by side)
                    real = checks_extra.osm_spacing(the_map, ref, PA[u], ta, PB[v], tb, REAL_OVERLAP_NEAR)
                    if real is not None:
                        gap, rdy = real
                        if abs(D[u, v] - gap) <= REAL_SPACING_TOL and abs(bdy - rdy) <= REAL_DY_TOL:
                            listed["overlap"] += 1
                            continue
                        out["real_apart"] = round(gap, 1)
            problems.append(out)

    ring_by_node = defaultdict(list)
    for s in segs:
        ring_by_node[s["a"]].append(s); ring_by_node[s["b"]].append(s)

    def on_ring(s):
        """Whether a piece is part of a roundabout: a closed loop of pieces no longer than
        RING_LEN (times the map's scale) whose nodes all lie about the same distance from its centre."""
        best, prev, todo = {s["b"]: 0.0}, {}, [(0.0, s["b"])]
        L0 = plan_len(samples[s["id"]])
        while todo:
            d, n = heapq.heappop(todo)
            if n == s["a"]:
                break
            if d > best.get(n, math.inf):
                continue
            for t in ring_by_node[n]:
                if t is s:
                    continue
                m = t["b"] if t["a"] == n else t["a"]
                dm = d + plan_len(samples[t["id"]])
                if dm + L0 <= ring_len and dm < best.get(m, math.inf):
                    best[m], prev[m] = dm, n
                    heapq.heappush(todo, (dm, m))
        if s["a"] not in prev:
            return False
        loop, n = [s["a"]], s["a"]
        while n != s["b"]:
            n = prev[n]
            loop.append(n)
        if len(loop) < 3:
            return False
        P = np.array([nodes[n]["pos"] for n in loop if n in nodes], float)[:, [0, 2]]
        r = np.hypot(*(P - P.mean(axis=0)).T)
        return r.mean() > 1 and r.std() < RING_ROUND * r.mean()

    def mouth_from_real(s, rail):
        """Why a slope's mouth (its start node) is out of place against the real line, or None.
        It is where the real line is not underground at the mouth (structure.json, the real
        line of the mode running the built way within STEEP_MATCH) and the built tunnel beyond
        it is longer than the real underground stretch along it by more than OUTWARD_MOUTH:
        the build tunnels under a real open road (the Gracefield Road loop, 8446,4323: 118 m of
        tunnel for a 40 m real underpass, its mouth in a real cutting). portals.py lets a tunnel
        run OUTWARD_MOUTH past its real portal; on true scale the next largest excess is 67 m
        (-3208,1233), and the Johnsonville ramps, which the user has seen and likes, are 40 m.
        Where no real line runs the built way at the mouth, nothing is known and it is None."""
        import portals
        Q = samples[s["id"]]
        jr = ref.aligned(Q[0, 0], Q[0, 2], Q[1, 0] - Q[0, 0], Q[1, 2] - Q[0, 2], rail, STEEP_MATCH)[0]
        if jr < 0 or ref.cls[jr] == "tunnel":
            return None
        node, seen, built, real = s["a"], {s["id"]}, 0.0, 0.0
        steps, under = [], []
        while True:
            nxt = [t for t in ring_by_node[node] if t["id"] not in seen and kind_of(t["prefab"]) == "tunnel"]
            if not nxt:
                break
            t = nxt[0]
            seen.add(t["id"])
            Q = samples[t["id"]]
            T = np.gradient(Q[:, [0, 2]], axis=0)
            ds_ = np.hypot(*np.diff(Q[:, [0, 2]], axis=0).T)
            j = ref.aligned(Q[:-1, 0], Q[:-1, 2], T[:-1, 0], T[:-1, 1], rail, STEEP_MATCH)
            built += float(ds_.sum())
            tun = (j >= 0) & (ref.cls[np.maximum(j, 0)] == "tunnel")
            real += float(ds_[tun].sum())
            fwd = t["a"] == node
            steps.append(ds_ if fwd else ds_[::-1]); under.append(tun if fwd else tun[::-1])
            node = t["b"] if fwd else t["a"]
        # an open stretch between two real tunnels is where portals.py planned the two as one
        # (JOIN_GAP), not a mouth out in the open: the Johnsonville line's tunnels 1 and 2 at
        # Kaiwharawhara, 62 m apart on true scale. Only the open stretches at the two ends count
        if steps:
            ds_all, tun_all = np.concatenate(steps), np.concatenate(under)
            if tun_all.any():
                k0, k1 = int(np.argmax(tun_all)), len(tun_all) - 1 - int(np.argmax(tun_all[::-1]))
                built -= float(ds_all[k0:k1 + 1][~tun_all[k0:k1 + 1]].sum())
        excess = built - real
        if excess > portals.OUTWARD_MOUTH * the_map.scale:
            return f"mouth in the open, tunnel {excess:.0f} m longer than the real one"
        return None

    def at(s, u, **extra):
        P = samples[s["id"]]
        return {"x": float(P[u][0]), "z": float(P[u][2]), "pieces": [s["prefab"]], "segments": [s["id"]], **extra}

    # stretches of ground pieces far above or below the ground, kept per segment end so that
    # a stretch running on through a node into the next piece counts as one
    scar_end = {}
    for s in segs:
        if skip(s):
            continue
        k = kind_of(s["prefab"])
        P, G = samples[s["id"]], under[s["id"]]
        ds = np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2]))
        if k == "tunnel":
            # the game heaps the land up to TUNNEL_TOP over the road; only a heap the real land
            # hasn't got counts (the inside of a tunnel can't be seen)
            cover = G - P[:, 1]
            heap = TUNNEL_TOP - cover
            long_ = [r for r in runs(heap > HEAP_MIN, ds) if r[2] >= HEAP_LEN]
            if long_:
                real = ref.dem(P[:, 0], P[:, 2])
                over = (P[:, 1] + TUNNEL_TOP) - real
                bad = [r for r in long_ if not np.all(np.isfinite(over[r[0]:r[1] + 1]))
                       or np.nanmax(over[r[0]:r[1] + 1]) > HEAP_MIN]
                if bad:
                    a_, b_, _ = bad[0]
                    u = a_ + int(np.argmin(cover[a_:b_ + 1]))
                    problems.append({"type": "tunnel", **at(s, u, cover=round(float(cover[u]), 1))})
                else:
                    listed["heap"] += 1
        elif k == "slope":
            # the game levels the land along a slope from SLOPE_TOP over the road at its start
            # node to the road at its end node: the start node must be the deep one, deep enough,
            # and the line it levels to must not stand over the land (it would heap it up)
            cover, raised = slope_test(P, G)
            if raised > SLOPE_RAISE:
                rise = slope_line(P) - G
                long_ = [r for r in runs(rise > SLOPE_RAISE, ds) if r[2] >= SLOPE_RUN]
                if long_:
                    # the real land beside the cutting, both sides: where it is as high as the
                    # levelled line, the heightmap smeared a real bank and the heap matches it
                    T = np.gradient(P[:, [0, 2]], axis=0)
                    T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
                    Nrm = np.stack([-T[:, 1], T[:, 0]], 1)
                    hw_ = corners.half_width(s["prefab"])
                    side = []
                    for sgn in (1, -1):
                        h = np.max([ref.dem(P[:, 0] + sgn * (hw_ + o) * Nrm[:, 0], P[:, 2] + sgn * (hw_ + o) * Nrm[:, 1])
                                    for o in SLOPE_SIDES], axis=0)
                        side.append(h)
                    line = slope_line(P)
                    real_bank = all(np.all(np.isfinite(h[a_:b_ + 1])) and np.all(line[a_:b_ + 1] - h[a_:b_ + 1] <= SLOPE_RAISE)
                                    for h in side for a_, b_, _ in long_)
                    if real_bank:
                        listed["bank"] += 1
                    else:
                        problems.append({"type": "tunnel", **at(s, 0, cover=round(cover, 1), height=round(raised, 1))})
                elif raised > SLOPE_SPIKE:
                    # a short spike this high is a visible lump whatever its length
                    problems.append({"type": "tunnel", **at(s, 0, cover=round(cover, 1), height=round(raised, 1))})
                else:
                    listed["shortheap"] += 1
        elif k == "elevated":
            below = G - P[:, 1]
            if below.max() > ELEV_BELOW:
                # the real road under the deck: only a deck clearly under it digs a trench the
                # real place hasn't got
                rail = base_name(s["prefab"]) == "Train Track"
                T = np.gradient(P[:, [0, 2]], axis=0)
                real, rcls = ref.height(P[:, 0], P[:, 2], rail, ELEV_NEAR, T[:, 0], T[:, 1])
                along = np.concatenate([[0], np.cumsum(ds)])
                inner = (along > ELEV_NEAR) & (along < along[-1] - ELEV_NEAR)
                low = inner & np.isfinite(real) & (real - P[:, 1] > ELEV_REAL)
                long_ = [r for r in runs(low, ds) if r[2] >= ELEV_RUN]
                if long_:
                    a_, b_, L = max(long_, key=lambda r: r[2])
                    u = a_ + int(np.argmax((real - P[:, 1])[a_:b_ + 1]))
                    problems.append({"type": "elevated", **at(s, u, below=round(float(below.max()), 1),
                                                             below_real=round(float(real[u] - P[u, 1]), 1),
                                                             real_class=str(rcls[u]) or "dem", length=round(L))})
                else:
                    listed["elevated"] += 1
            low = (P[:, 1] < DECK_MIN) & (G < SEA)
            if low.any():
                u = int(np.argmin(np.where(low, P[:, 1], np.inf)))
                problems.append({"type": "water", **at(s, u, deck=round(float(P[u][1]), 1))})
        elif k == "ground":
            wet = [r for r in runs(G < SEA, ds) if r[2] >= WET_LEN or len(P) == r[1] - r[0] + 1]
            if wet and SEA - G.min() <= WET_REAL_DEPTH and P[:, 1].min() >= SEA + WET_REAL_UP:
                # a wharf or reclaimed strip the 16 m heightmap reads as shallow sea: where the
                # real ground under the whole wet stretch (LiDAR DEM) stands WET_REAL_UP over the
                # sea, and the road does too, the piece's band lifts a dry strip under it as the
                # real wharf is (Clyde Quay Wharf on the 1.5x map: road 1.5 m up, real deck 2.7
                # to 4.2 m, heightmap 0.5 m under the sea). Listed, not counted
                wet_idx = np.concatenate([np.arange(a_, b_ + 1) for a_, b_, _ in wet])
                dem_wet = ref.dem(P[wet_idx, 0], P[wet_idx, 2])
                if np.all(np.isfinite(dem_wet)) and dem_wet.min() >= SEA + WET_REAL_UP:
                    listed["wharf"] += 1
                    wet = []
            if wet:
                u = int(np.argmin(G))
                problems.append({"type": "water", **at(s, u, depth=round(float(SEA - G.min()), 1),
                                                       length=round(sum(r[2] for r in wet)))})
            diff = P[:, 1] - G
            bad = np.abs(diff) > SCAR
            # against the real bare ground at the built line: a cut or bank the real road has
            # too is the game putting back what the 16 m heightmap smoothed away
            dd = P[:, 1] - ref.dem(P[:, 0], P[:, 2]) if bad.any() else np.zeros(len(P))
            # under a real bridge of another way the bare earth is that bridge's deck read
            # through (RealRef.height gives NaN there): the road under it is unknown, and the cut
            # the game makes is the real underpass (Boulcott Street under The Terrace, 1.75x
            # map, 8 m under the deck). The road over it is judged as floating
            under_bridge = np.zeros(len(P), bool)
            if bad.any():
                T_ = np.gradient(P[:, [0, 2]], axis=0)
                hr_, _ = ref.height(P[:, 0], P[:, 2], base_name(s["prefab"]) == "Train Track", ELEV_NEAR,
                                    T_[:, 0], T_[:, 1])
                under_bridge = ~np.isfinite(hr_) & np.isfinite(dd)
            real_bad = bad & ~under_bridge & (~np.isfinite(dd) | ((np.sign(dd) == np.sign(diff)) & (np.abs(dd) > SCAR_REAL)))
            listed["scar"] += sum(1 for r in runs(bad, ds) if r[2] >= SCAR_LEN
                                  and not any(q[2] >= SCAR_LEN and r[0] <= q[0] <= r[1] for q in runs(real_bad, ds)))
            stretches = runs(real_bad, ds)
            for a_, b_, L in stretches:
                if L >= SCAR_LEN:
                    u = a_ + int(np.argmax(np.abs(diff[a_:b_ + 1])))
                    problems.append({"type": "scar", **at(s, u, diff=round(float(diff[u]), 1), length=round(L),
                                                         real_diff=round(float(dd[u]), 1))})
            for end, node in ((0, s["a"]), (len(P) - 1, s["b"])):
                r = [r for r in stretches if r[0] <= end <= r[1]]
                if r:
                    a_, b_, L = r[0]
                    u = a_ + int(np.argmax(np.abs(diff[a_:b_ + 1])))
                    scar_end[(s["id"], node)] = (L, float(diff[u]), u)
        # steepness, over the length of the curve
        lim = GRADE.get(base_name(s["prefab"]))
        if lim is not None and ds.sum() > 1:
            g_ = abs(P[-1][1] - P[0][1]) / ds.sum()
            if g_ > lim + 0.001:
                rail = base_name(s["prefab"]) == "Train Track"
                if k == "slope":
                    # the game draws the mouth at the start node and levels the land to 12 m over
                    # the road there, so a mouth dives whatever the real approach does. Only a
                    # dive deeper than the game needs, or an open end off the real track, counts
                    # (the levelled line against the lowest land across the piece, SLOPE_WIDTH: the
                    # game levels its whole width to the line, and on a hillside the low edge
                    # stands under the centre)
                    T_ = np.gradient(P[:, [0, 2]], axis=0)
                    T_ /= np.maximum(np.hypot(T_[:, 0], T_[:, 1]), 1e-9)[:, None]
                    hw_ = corners.half_width(s["prefab"])
                    Gw = np.min([ground(P[:, 0] - k_ * hw_ * T_[:, 1], P[:, 2] + k_ * hw_ * T_[:, 0])
                                 for k_ in SLOPE_WIDTH] + [G], axis=0)
                    cover = slope_test(P, G, SLOPE_SPARE)[0]      # the mouth's depth on its centre line
                    raised = slope_test(P, Gw, SLOPE_SPARE)[1]
                    spare = cover >= SLOPE_DEEP and raised <= SLOPE_RAISE
                    j = ref.aligned(P[-1, 0], P[-1, 2], *(P[-1, [0, 2]] - P[-2, [0, 2]]), rail, STEEP_MATCH)[0]
                    off = (float(P[-1, 1] - ref.surface[j]) if j >= 0 and np.isfinite(ref.surface[j]) else 0.0)
                    far = mouth_from_real(s, rail)
                    if spare or abs(off) > SLOPE_SPARE or far is not None:
                        problems.append({"type": "steep", **at(s, len(P) // 2, grade=f"{g_ * 100:.1f}%",
                                                               why="mouth deeper than needed" if spare
                                                               else f"open end {off:+.1f} m off the real line"
                                                               if abs(off) > SLOPE_SPARE else far)})
                    else:
                        listed["mouth"] += 1
                else:
                    real = real_climb(ref, P, rail, STEEP_MATCH)
                    built = float(P[-1, 1] - P[0, 1])
                    if real is None or abs(built - (real[1] - real[0])) > max(STEEP_REAL, STEEP_REAL_PER * ds.sum()):
                        problems.append({"type": "steep", **at(s, len(P) // 2, grade=f"{g_ * 100:.1f}%")})
                    else:
                        listed["steep"] += 1
        # a single piece turning a long way, except a quarter of a roundabout's ring, which the
        # game draws as a smooth arc whatever it turns
        turn = angle(end_dir(s["bez"], True), -end_dir(s["bez"], False))
        if turn > TURN and not on_ring(s):
            problems.append({"type": "kink", **at(s, len(P) // 2, angle=round(turn))})

    # where exactly two pieces meet: how sharply the line bends, and scars running through
    by_node = defaultdict(list)
    for s in segs:
        by_node[s["a"]].append((s, True)); by_node[s["b"]].append((s, False))
    for nid, ends in by_node.items():
        if len(ends) != 2 or any(skip(s) for s, _ in ends):
            continue
        (s1, st1), (s2, st2) = ends
        bend = 180.0 - angle(end_dir(s1["bez"], st1), end_dir(s2["bez"], st2))
        rail = all(base_name(s["prefab"]) == "Train Track" for s, _ in ends)
        p = s1["bez"][0] if st1 else s1["bez"][3]
        if bend > (KINK_RAIL if rail else KINK_ROAD):
            problems.append({"type": "kink", "x": float(p[0]), "z": float(p[2]), "angle": round(bend),
                             "pieces": [s1["prefab"], s2["prefab"]], "segments": [s1["id"], s2["id"]]})
        e1, e2 = scar_end.get((s1["id"], nid)), scar_end.get((s2["id"], nid))
        if e1 and e2 and e1[0] < SCAR_LEN and e2[0] < SCAR_LEN and e1[0] + e2[0] >= SCAR_LEN:
            worst = e1 if abs(e1[1]) >= abs(e2[1]) else e2
            problems.append({"type": "scar", "x": float(p[0]), "z": float(p[2]), "diff": round(worst[1], 1),
                             "length": round(e1[0] + e2[0]), "pieces": [s1["prefab"], s2["prefab"]],
                             "segments": [s1["id"], s2["id"]]})

    for k_, n_ in listed.items():
        print(f"  {LISTED[k_]} (not counted): {n_}")
    try:
        problems = checks_extra.run(problems, dump, segs, samples, under, ground, nodes, heightmap, the_map,
                                    slow=lambda: _taken(extra_f))
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)

    # a piece that stands on the land with only its kerb hanging over a lower piece's band is the
    # wall check's fault seen from above: where that check counts a wall under the same piece,
    # the place is reported once, as the wall
    walled = {p["segments"][0] for p in problems if p["type"] == "wall" and p.get("segments")}
    twice = [p for p in problems if p["type"] == "floating" and p.get("edge") and set(p["segments"]) & walled]
    if twice:
        print(f"  floating at the kerb only, over a wall counted below (not counted twice): {len(twice)}")
        problems = [p for p in problems if not any(p is q for q in twice)]
    # likewise two ground pieces whose edges overlap with a step between them (one pavement hangs
    # over or is buried in the other) are the wall between them: where the wall check counts a
    # wall between the same two pieces, it is reported once, as the wall (the 8.4 m step at
    # 4335,5509 on true scale residential, triage A 173, counted under both names until
    # 10 December 2026). Lanes on lanes (over OVERLAP_REAL_MAX) still count as an overlap
    walled2 = {frozenset(p["segments"]) for p in problems if p["type"] == "wall" and p.get("segments")}
    twice = [p for p in problems if p.pop("_step", False) and frozenset(p["segments"]) in walled2]
    if twice:
        print(f"  overlaps at the edge between two ground pieces at a step, the wall counted below (not counted twice): {len(twice)}")
        problems = [p for p in problems if not any(p is q for q in twice)]

    # one report per place: merge problems of the same type within 80 m, keeping the worst
    worst_key = {"gap": min, "apart": min, "height": max, "cover": min, "below": max, "deck": min, "depth": max, "length": max,
                 "angle": max, "drop": max, "span": min, "cut": max, "theta": min, "up": max, "below_real": max, "intrude": max, "diff": lambda a, b: a if abs(a) >= abs(b) else b,
                 "grade": lambda a, b: max(a, b, key=lambda g: float(g[:-1]))}
    worst_key.update(checks_extra.WORST)
    if raw is not None:
        raw.extend(dict(p) for p in problems)
    merged = []
    for p in sorted(problems, key=lambda p: (p["type"], p["x"], p["z"])):
        for m in merged:
            at = m.get("_at", (m["x"], m["z"]))
            if m["type"] == p["type"] and math.hypot(at[0] - p["x"], at[1] - p["z"]) < 80:
                m["count"] += 1
                m["segments"] = sorted(set(m["segments"]) | set(p["segments"]))
                m["pieces"] = sorted(set(m["pieces"]) | set(p["pieces"]))
                # a wall is reported at its highest piece, with the land between there. It used to
                # keep the first piece's height: the wall at (1538, 7668) on the 1.5x residential
                # map, 3.4 m at its highest, was listed as 2.1 m. The place the merge measures
                # from stays the first one's, so the places are grouped as before
                if p["type"] == "wall" and p["higher"] > m["higher"]:
                    m["_at"] = at
                    m.update({k: p[k] for k in ("x", "z", "higher", "between")})
                for k, f in worst_key.items():
                    if k in p and k in m:
                        m[k] = f(m[k], p[k])
                break
        else:
            merged.append({**p, "count": 1})
    for m in merged:
        m.pop("_at", None)
    return merged


# what each kind's "not counted" line says: faults the real place has too
LISTED = {"elevated": "elevated decks in a trench where the real road is as low (or unknown under a real bridge)",
          "scar": "scars that match the real ground (not over 3 m off the DEM the same way)",
          "steep": "steep pieces that climb as the real road or track does",
          "mouth": "steep tunnel mouths (the game needs the dive)",
          "crossing": "crossings as tight as the real one, with headroom left",
          "overlap": "overlaps that copy real roads edge to edge, or a street passing under a real bridge",
          "heap": "tunnel heaps on a real ridge",
          "bank": "slope heaps on a real bank",
          "shortheap": "slope heaps under 8 m long and 3 m high",
          "wharf": "streets on a real wharf or reclaimed strip the heightmap reads as shallow sea"}

ORDER = ["floating", "pillar", "swallowed", "short", "longcut", "gap", "island", "crossing", "overlap", "tunnel", "elevated", "water", "scar", "steep", "kink"]
ORDER += [t for t in checks_extra.TYPES if t not in ORDER]


# Pieces in a city's dump that are neither road nor track: a transport line's own path ("Train
# Line", "Bus Line": it runs wherever the line's vehicles do, through the tunnels too, and was
# measured as a ground piece against the streets far above it, which gave most of the false
# walls, side cuts, overlaps, gaps, crossings and short pieces in the 1.5x city), pipes, power
# lines and the paths of ships and aircraft.
NOT_NETWORK = ("Bus Line", "Train Line", "Tram Line", "Metro Line", "Monorail Line", "Trolleybus Line", "Ferry Line",
               "Blimp Line", "Helicopter Line", "Cable Car Line", "Sightseeing Bus Line", "Ship Line", "Airplane Line",
               "Ship Path", "Ferry Path", "Airplane Path", "Blimp Path", "Helicopter Path", "Cable Car Path",
               "Water Pipe", "Heating Pipe", "Power Line", "Pedestrian Connection", "Cargo Connection")


# A building's own pieces that no vehicle of the road or rail network uses: a harbour's docks and
# dockways, an airport's runway, taxiways and stands, a metro station's own track. The game lays
# them with the building (they carry the Untouchable flag), so they sit in the water, cut the
# shore and turn 90 degrees as the building wants; the build makes none of them. Measured as
# roads they gave 31 false islands, waters, scars and kinks on each of the 1.5x and 1.75x maps
# (10 December 2026). A building's own road or cargo track (Harbor Road, Train Cargo Track) is
# kept: whether it joins the streets matters.
BUILDING_ONLY = ("Dock", "Airplane", "Metro Station Track")


def building_only(s):
    return "Untouchable" in (s.get("flags") or "") and any(w in (s.get("prefab") or "") for w in BUILDING_ONLY)


def roads_and_tracks(dump):
    """The dump without the pieces that are neither road nor track (NOT_NETWORK, and a building's
    own docks, runways and station track: building_only), and without the nodes only they use.
    Says how many went."""
    out = [s for s in dump["segments"] if any(w in (s.get("prefab") or "") for w in NOT_NETWORK) or building_only(s)]
    if not out:
        return dump
    gone = {id(s) for s in out}
    keep = [s for s in dump["segments"] if id(s) not in gone]
    theirs = {n for s in out for n in (s.get("a"), s.get("b"))} - {n for s in keep for n in (s.get("a"), s.get("b"))}
    names = defaultdict(int)
    for s in out:
        names[s.get("prefab")] += 1
    print("  left out, neither road nor track: " + ", ".join(f"{v} {k}" for k, v in sorted(names.items())))
    return {**dump, "segments": keep, "nodes": [n for n in dump["nodes"] if n["id"] not in theirs]}


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dump", nargs="?", help="a dump written by game.py dump; without it the game is asked")
    ap.add_argument("--xml", action="append", default=[], help="a Move It file to check instead (repeat for more)")
    ap.add_argument("--shots", type=int, default=0, help="screenshot the first N problems (needs the game)")
    ap.add_argument("--heightmap",
                    help="the ground to check against (default: the map's own with roads.png)")
    ap.add_argument("--map", choices=maps.NAMES,
                    help="which map the network is on (default: the map whose folder the --xml files "
                         "are in, or true scale)")
    ap.add_argument("--out", help="where to write the list as json (default shots/check.json for "
                                  "the game, shots/check_offline.json with --xml; under shots/MAP/ "
                                  "for the other maps)")
    ap.add_argument("--editor", action="store_true",
                    help="also print how many ground pieces float over the Map Editor's ground (never counted)")
    a = ap.parse_args(argv)
    a.xml = [os.path.join(game.ROOT, p) if not os.path.isabs(p) else p for p in a.xml]
    # the map: --map, or the folder the --xml files are in. Files from two maps, or from one map
    # checked as another, would be checked on the wrong ground
    found = {m.name for m in (maps.for_path(p, default=None) for p in a.xml) if m}
    if len(found) > 1:
        ap.error("the --xml files are from different maps: " + ", ".join(sorted(found)))
    if a.map and found and found != {a.map}:
        ap.error(f"the --xml files are from the {found.pop()} map, not {a.map}")
    # a check of the game's own network is of the map other_map.py last put in
    held = game.map_in_game() if not (a.xml or a.dump) else maps.TRUE
    the_map = maps.get(a.map or (found.pop() if found else held))
    if not a.heightmap:
        a.heightmap = the_map.land
    if a.xml:
        dump = load_xml(a.xml)
    elif a.dump:
        dump = json.load(open(a.dump, encoding="utf-8"))
    else:
        dump = game.ok(game.send(["dump"], timeout=120))
    probs = check(dump, a.heightmap, the_map, editor=a.editor)
    probs.sort(key=lambda p: (ORDER.index(p["type"]), -p["count"]))
    counts = defaultdict(int)
    for p in probs:
        counts[p["type"]] += 1
    print("places with problems: " + ", ".join(f"{k} {v}" for k, v in counts.items()) if probs else "no problems found")
    for n, p in enumerate(probs, 1):
        extra = {k: p[k] for k in ("gap", "apart", "height", "length", "cover", "below", "deck", "depth", "diff", "grade", "angle", "drop", "span", "cut", "theta", "up", "cause", "really", "below_real", "real_class", "real_diff", "real_gap", "intrude", "real_apart") if k in p}
        extra.update({k: p[k] for k in checks_extra.KEYS if k in p})
        print(f"{n:3d}. {p['type']:9s} at x {p['x']:7.0f}, z {p['z']:7.0f}  {extra}  {' / '.join(p['pieces'])}")
    # an offline check of the Move It files is kept apart from the game's own check, and the
    # other maps' checks apart from the true-scale map's
    out = a.out or os.path.join(game.SHOTS, *([] if the_map.is_true_scale else [the_map.name]),
                                "check_offline.json" if a.xml else "check.json")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(probs, fh, indent=1)
    for n, p in enumerate(probs[:a.shots], 1):
        print(game.shot(p["x"], p["z"], 250, 0, 60, name=f"check_{n:02d}"))


if __name__ == "__main__":
    main(sys.argv[1:])
