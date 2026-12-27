"""More checks for check_net.py, kept in their own file so check_net stays small.

check_net.check calls run() once it has its own list of problems. run() takes away two kinds
of false alarm from that list and adds five new kinds of fault:

  short     a piece shorter than the junctions at its two ends. The game cuts every piece back
            at a junction or bend to make room for it; where the cuts from the two ends meet or
            pass each other, the piece has less than 2 m of its own left and the game draws a
            black triangle or a sliver. The game's own road tool makes the same test before it
            lets a piece be built (NetTool.CanCreateSegment: the far corner must lie at least
            2 m ahead of the near one along the piece). The corners come from terrain_sim's copy
            of NetSegment.CalculateCorner, and the span is measured near the middle of the piece
            (SPAN_EDGE), where it matched the game's lanes best. Only for Move It files: a dump
            of the game has the real lanes, and check_net's "swallowed" check reads those.
  portal    a tunnel piece that comes out of the ground with no slope piece: it meets a ground,
            elevated or bridge piece directly, or stops dead short of the map edge. The game
            only draws a tunnel mouth at the start of a slope piece, so the road pops out of
            the hillside. Also a slope piece whose deep end (its start node) joins no tunnel.
  ramp      a ramp that leaves or joins a motorway at a sharp angle, or a street that meets the
            motorway part way along. At a node where a ramp meets motorway pieces (three pieces
            or more), or a street meets a motorway running on through it, the ramp should run
            within RAMP_ANGLE of a motorway piece or another ramp going the same way, or of
            straight on from a motorway piece where the motorway becomes ramps (12 to 25 degrees
            is the game's good range, see review/game_rules/README.md section 2). A sharp join
            stops no traffic, and Wellington's SH2 has real at-grade junctions and links that
            meet at 50 to 90 degrees, so it counts only where it is more than RAMP_REAL_SLACK
            sharper than the real join (real_join_angle), or there is no real link there.
  toosteep  a street piece steeper than the game allows: its nodes are further apart in height
            than m_maxSlope (25% for every road piece) of the distance between them in plan, or
            the road between its corners climbs more than twice that, the game's own "slope too
            steep" test (NetTool.CanCreateSegment); each corner takes its node's height, so a
            piece cut short by its junctions climbs its whole height in a few metres. check_net's
            "steep" is the build's own, stricter limit; this is what the game would refuse to build.
            The build bypasses the road tool, so nothing stops it in the game: it counts only
            where the climb between the nodes differs from the real street's between the same
            places (structure.json) by over TOOSTEEP_REAL; a real steep street is listed.
  sidecut   the land beside a ground piece rises or falls steeply. The game levels a band beside
            each ground piece to the road's height: 5.7 m beyond its edge and then a 12 m fade
            to the raw land on a city's bought tiles, 22.6 m with a hard edge in the Map Editor.
            So the height between the road and the raw land SIDE_OUT m out from the road's edge
            becomes a bank 12 m wide in a city and a sheer step in the editor. A stretch where it
            is more than SIDE_STEP m for at least SIDE_LEN m is reported, with the step ("step",
            up positive) and how far the road sits under (positive) or over the land on its own
            centre line ("dug"). Where structure.json has the real road or railway within
            REAL_NEAR m it also gives the same step measured from the real line at its real
            height ("real"), so step minus real is what the build itself adds: on bb6b403 that
            is over 3 m at 42 of 130 places, nearly all SH1, SH2 and the Johnsonville line.
            Land within the band of another ground or slope piece is left out (that piece
            shapes it, and check_net's "floating" judges it), and so is land under the sea.
            structure.json has only the roads the default build uses, so for a street it has no
            line within SIDE_DEM_NEAR m of, "real" is the same step on the real ground: the LiDAR
            DEM at the same offset from the nearest OpenStreetMap road, less the DEM on that road
            ("real_road" is the built road less that real surface). Wellington's hill streets are
            benched into slopes that rise 15 to 28 m within 17 m of the road (7 December 2026:
            all 33 side cuts on the 1.5x and 1.75x residential maps were within 3 m of the real
            step, the road within 2.5 m of its real height), and such a bank is the real place.

False alarms taken away:
  kink      pieces of a roundabout's ring: each quarter of a small ring turns 60 degrees or
            more, which is the ring's shape, not a kink
  overlap   two pieces of one line joined through a short piece or two (NEAR_JOIN m of line or
            less, turning less than NEAR_FOLD degrees), such as a tunnel, its short last piece
            and the slope beyond it at a portal: check_net measures from centre lines, so the
            ends of the two pieces, a few metres apart along the line, look like an overlap.
            The game draws them as one road. A line that folds back on itself is still
            reported. Also two pieces of the same roundabout
"""
import math
from collections import defaultdict

import numpy as np

TYPES = ["short", "portal", "ramp", "toosteep", "sidecut", "wall"]
# kinks and long cuts against the real lines (judge_kinks, judge_longcuts)
KINK_CHORD = 10.0    # the bend where two pieces meet is measured on chords this long (real metres)
REAL_KINK_NEAR = 15.0  # the real line at a node is the nearest of its mode within this
KINK_TAN = 8.0       # a real line's direction at a place is that of its samples within this
KINK_END_NEAR = 12.0 # real_heading: the real line at a piece's end is one within this of the end...
KINK_BEYOND = 3.0    # real_tangent_beyond: the real line's samples beyond an end must run at least this far
KINK_ALONG = 45.0    # ... within this many degrees of the piece's own direction there
KINK_FOLD = 30.0     # two pieces alone at a node whose KINK_CHORD chords leave within this many degrees
                     # of each other fold over each other: half a road's width (8 m) is more than
                     # 10 m x sin 30, so the meshes overlap near the node. Counted whatever the real
                     # road does (Boulcott Street link, -3854,-1787, 151 degrees)
KINK_BACK = 1.0      # a piece whose kerb, offset its half width from the centre line, runs backwards
                     # for more than this many metres pinches its inner corner to a point (or folds
                     # it over): it counts whatever the real road does. On the 1.2x tertiary build
                     # (6 December 2026) every piece over 1 m showed a pinched kerb in the game
                     # (Amity St teardrop 5.9, Mt Victoria hairpin 5.4, Holly St T 13.9) and every
                     # bend at 0 a rounded one (Linden St, 83 degrees)
KERB_JUNCTION = 4.0  # see judge_kinks: how far past the widest half width a junction covers a pinch
OSM_KINK_STEP = 2.0  # a street structure.json doesn't have is compared with its OpenStreetMap line,
                     # resampled this often (real metres)
WEDGE_MAX = 1.0      # a long cut on a grade leaves a step of grade x cut at its inner corner (the game
                     # holds both corners at the node's height); over this it counts
LC_CHORDS = (30.0, 60.0)      # a long merge's angle is measured on chords this long (real metres)...
LC_ANGLE_SLACK = (8.0, 5.0)   # ...and counts if the build is shallower than the real roads by both
REAL_SAME = 5.0      # two built chords whose real chords (real_chord) are within this many degrees
                     # matched the same real direction: there is no real angle to compare with
LC_TANGENT = 5.0     # a long cut whose piece meets another within this many degrees at the node...
LC_NEAR_SPAN = 4.0   # ...and has less than this left between its corners (twice corners.SPAN) is a
                     # near-swallowed entry run into the other tangentially: it counts (the Lower
                     # Hutt roundabout entry, 6948,6844: 1.3 degrees, 2.1 m left)
LC_EAT_PAD = 2.0    # a node of another line within the piece's half width plus this of its cut part...
LC_EAT_DY = 6.0      # ...and this close in height is taken into the stretched junction
KEYS = ("step", "real", "dug", "limit", "why", "excess", "radius", "between", "higher", "edge", "back")   # values the report prints, besides check_net's own
WORST = {"step": lambda a, b: a if abs(a) >= abs(b) else b, "real": lambda a, b: a if abs(a) >= abs(b) else b,
         "dug": lambda a, b: a if abs(a) >= abs(b) else b, "excess": max, "radius": min}

SPAN_EDGE = 0.6      # the span is measured a fifth of the half width either side of the centre (0.6 of
                     # one edge and 0.4 of the other): against the game's own lanes in shots/dump.json
                     # this found 280 of the 316 pieces the game swallowed and flagged 27 it didn't,
                     # where the edges themselves (the road tool's test) flag 156 too many
SPAN_MIN = 2.0       # the game's road tool wants the far corner at least this far ahead of the near one
MAX_SLOPE = 0.25     # NetInfo.m_maxSlope for every road and rail piece the build uses (shots/netinfo.json)
TOOSTEEP_REAL = 1.5  # a piece that climbs within this of the real street between the same two places
TOOSTEEP_MATCH = 20.0  # (the nearest real line running the same way within this, structure.MATCH) is
                     # a real steep street: listed, not counted
STEP_MIN = 0.5       # a street piece climbing less than this between its corners isn't judged steep
RAMP_ANGLE = 30.0    # a ramp further than this off its motorway at the node is a sharp join
RAMP_REAL_SLACK = 15.0  # ...and counts only when it is this many degrees sharper than the real join
RAMP_NEAR = 30.0     # the real link or street the ramp was built from ends within this of the node
RAMP_MAIN_NEAR = 20.0   # and the real motorway or trunk it joins passes within this of that end
RAMP_TAN = 10        # samples (2 m apart in structure.json) the real directions are taken over: ~20 m
MAIN_KINDS = ("motorway", "trunk")
EDGE = 8400.0        # a tunnel that stops this far out is at the map edge, for an outside connection
SIDE_OUT = 17.7      # the raw land this far beyond a piece's edge: 5.7 m band and 12 m fade in a city
SIDE_STEP = 15.0     # a bank higher than this, over a 12 m fade, is steeper than 50 degrees
SIDE_LEN = 60.0      # ...for at least this far along the piece
STRUCTURE = "true scale/Wellington structure.json"   # the real lines, from structure.py
REAL_NEAR = 30.0     # a real line this close to a side cut is the one it was built from
SIDE_DEM_NEAR = 15.0 # where structure.json has no line there (the streets), the OpenStreetMap road this
                     # close (real metres) is the one, and the LiDAR DEM beside it gives the real step
SIDE_MATCH = 5.0     # a side cut no more than this worse than the real road's own bank, the same way
                     # (cut or fill), is a real cutting or embankment: listed, not counted
BAND = 17.7          # land within a piece's half width plus this is shaped by that piece
NEAR_JOIN = 25.0     # pieces on one line joined through this much of it or less...
NEAR_FOLD = 45.0     # ...that turns less than this between them don't overlap each other
NEAR_ROUND = 120.0   # ...nor do they where it turns less than this and no piece of it, nor either of the
                     # two, has a pinched kerb (kerb_back over KINK_BACK): round a bend drawn on a
                     # radius over the half width the inner kerbs can't cross, however close the
                     # centre lines of the pieces before and after it come (the 8 m piece round a
                     # 50 degree corner put its two neighbours 5 m "into" each other, 7 December 2026)
RING_MAX = 450.0     # a loop of one-way pieces up to this long...
RING_RADIUS = 70.0   # ...under this radius (both for true scale, times the map's scale on the others)...
RING_ROUND = 1.4     # ...and no further than this times its nearest point from its middle is a roundabout
SEA = 40.0
# wall: two ground pieces side by side at different heights with too little land between them
WALL_BAND = 5.66     # a ground piece levels the land this far beyond its edge to its own height, in a
                     # city's bought tiles (review/game_rules/README.md), and the lower of two levels wins
WALL_GRID = 2.0      # half a cell of the city's 4 m ground: how much further the lower level can land
WALL_DY = 2.0        # the higher piece's edge left hanging this far over the lower one's level can show a
                     # gap under the road (under it the road's own skirt hides the step) ...
WALL_COUNT = float(__import__("os").environ.get("CHECK_WALL_COUNT", "2.5"))
                     # ... and it counts where it is over this at its worst place (the most height less
                     # land between). Of 14 walls of 2.0 to 2.4 m there shot from two sides in a city on the 1.5x residential map (7 December 2026,
                     # shots/1.5x residential/lowwalls), 13 showed no sky: the slab's side hid the step.
                     # The one that did, (1538, 7668), was reported as 2.1 m but is the low end of a wall
                     # 3.4 m high 8 m further along (check_net's merged report kept the first piece's
                     # height, not the highest). Walls from WALL_DY to this are listed, not counted
WALL_LEN = 8.0       # ...for this far along the higher piece
WALL_NODE = 12.0     # not judged this close to a node the two pieces share or are one piece from

MOTORWAY = ("Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway")
RAMP = ("HighwayRamp",)
CITY = ("Basic Road", "Medium Road", "Large Road", "Large Road with Tree Median", "Oneway Road",
        "Large Oneway", "Small 4 Lane Road", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road",
        "Twoway Bus Only Expressway")


def _cn():
    import check_net
    return check_net


def slow_part(segs, nodes, samples, heightmap=None, the_map=None):
    """run's two slowest checks, short_pieces and walls, which need nothing the others find, so
    check_net can run them in another process: (short_pieces' problems, the steep street
    pieces it listed, walls' problems)."""
    the_map = _cn().map_of(heightmap, the_map)
    net = Network(segs, nodes, the_map.scale)
    listed = [0]
    short = short_pieces(net, samples, from_game=any(s.get("lanes") for s in segs), ref=real_ref(the_map),
                         listed=listed)
    return short, listed[0], walls(net, samples)


def run(problems, dump, segs, samples, under, ground, nodes, heightmap=None, the_map=None, slow=None):
    """check_net's problems with the false alarms taken out and the new faults added. the_map is
    the maps.Map the network is on (check_net.map_of picks it from the heightmap if not given).
    slow, if given, returns slow_part's answer, worked out elsewhere."""
    cn = _cn()
    the_map = cn.map_of(heightmap, the_map)
    net = Network(segs, nodes, the_map.scale)
    problems = drop_false(problems, net)
    ref = real_ref(the_map)
    problems = judge_kinks(problems, net, ref)
    problems = judge_longcuts(problems, net, ref)
    problems += portals(net)
    problems += ramps(net, real_ref(the_map))
    steep_listed = [0]
    problems += too_steep(net, samples, ref, steep_listed)
    # the real lines, moved onto this map (the_map, from the heightmap's folder)
    problems += side_cuts(net, samples, ground,
                          real_lines(the_map.frame(the_map.natural) if the_map is not None else None),
                          the_map=the_map)
    short, listed_, wall = slow() if slow else slow_part(segs, nodes, samples, heightmap, the_map)
    steep_listed[0] += listed_
    problems += short
    problems += wall
    if steep_listed[0]:
        print(f"  steep street pieces that match the real street (not counted): {steep_listed[0]}")
    return problems


class Network:
    """The segments by node, with the bits the checks share."""
    def __init__(self, segs, nodes, scale=1.0):
        cn = _cn()
        self.scale = scale       # the map's: one real metre is this many game metres
        self.segs = [s for s in segs if "Connection" not in (s["prefab"] or "")]
        self.byid = {s["id"]: s for s in self.segs}
        self.nodes = nodes
        self.at = defaultdict(list)
        for s in self.segs:
            self.at[s["a"]].append(s)
            self.at[s["b"]].append(s)
        self.length = {s["id"]: cn.plan_len(cn.bezier(s["bez"], 12)) for s in self.segs}
        self.kind = {s["id"]: cn.kind_of(s["prefab"]) for s in self.segs}
        self.base = {s["id"]: cn.base_name(s["prefab"]) for s in self.segs}
        self._rings = None

    def pos(self, nid, s=None):
        n = self.nodes.get(nid)
        if n is not None:
            return np.array(n["pos"], float)
        return np.array(s["bez"][0] if s["a"] == nid else s["bez"][3], float)

    def dir_at(self, s, nid):
        """Plan direction the segment leaves node nid in, as a unit vector."""
        d = _cn().end_dir(s["bez"], s["a"] == nid)
        n = math.hypot(*d)
        return d / n if n > 0 else d

    def joined_within(self, sa, sb, limit):
        """Where segments sa and sb are joined end to end along one line, through nodes where
        only that line meets, with at most limit metres of pieces between them: the node of sa
        and the node of sb at the two ends of the join, or None."""
        goal = {sb["a"], sb["b"]}
        best = {sa["a"]: 0.0, sa["b"]: 0.0}
        origin = {sa["a"]: sa["a"], sa["b"]: sa["b"]}
        todo = [(0.0, sa["a"]), (0.0, sa["b"])]
        while todo:
            todo.sort()
            d, n = todo.pop(0)
            if n in goal:
                return origin[n], n
            if d > best.get(n, math.inf) or len(self.at[n]) != 2:
                continue
            for t in self.at[n]:
                if t["id"] in (sa["id"], sb["id"]):
                    continue
                m = t["b"] if t["a"] == n else t["a"]
                dm = d + self.length[t["id"]]
                if dm <= limit and dm < best.get(m, math.inf):
                    best[m] = dm
                    origin[m] = origin[n]
                    todo.append((dm, m))
        return None

    def between(self, sa, sb, limit):
        """The pieces between sa and sb along one line through nodes where only that line
        meets, at most limit metres of them, or None if they aren't joined so."""
        for start in (sa["a"], sa["b"]):
            n, prev, path, L = start, sa, [], 0.0
            while len(self.at[n]) == 2:
                t = next(x for x in self.at[n] if x["id"] != prev["id"]) if self.at[n][0]["id"] != self.at[n][1]["id"] else None
                if t is None:
                    break
                if t["id"] == sb["id"]:
                    return path
                L += self.length[t["id"]]
                if L > limit or t["id"] == sa["id"]:
                    break
                path.append(t)
                n, prev = (t["b"] if t["a"] == n else t["a"]), t
        return None

    def rounds(self, sa, sb, limit, fold):
        """Whether sb carries on from sa round a bend the pieces can show: joined through at
        most limit metres of line, turning less than fold, with no pinched kerb on the way."""
        mid = self.between(sa, sb, limit)
        if mid is None:
            return False
        j = self.joined_within(sa, sb, limit)
        if j is None or _cn().angle(-self.dir_at(sa, j[0]), self.dir_at(sb, j[1])) >= fold:
            return False
        import corners
        return all(kerb_back(t, corners.half_width(t["prefab"])) <= KINK_BACK for t in [sa, sb] + mid)

    def runs_on(self, sa, sb, limit, fold):
        """Whether sb carries on from sa along one line (see joined_within) without the line
        turning more than fold degrees between them."""
        j = self.joined_within(sa, sb, limit)
        if j is None:
            return False
        out_of_a = -self.dir_at(sa, j[0])          # the way the line leaves sa
        into_b = self.dir_at(sb, j[1])             # the way it enters sb
        return _cn().angle(out_of_a, into_b) < fold

    def rings(self):
        """The segment ids that lie on a roundabout, each with the set of its ring: a round loop
        of one-way pieces of the same kind, followed the way traffic drives (start node to end
        node), no longer than RING_MAX times the map's scale."""
        if self._rings is not None:
            return self._rings
        out = {}
        leaving = defaultdict(list)
        for s in self.segs:
            leaving[s["a"]].append(s)
        oneway = lambda s: self.base[s["id"]] in ("Oneway Road", "Large Oneway", "Small 3 Lane 1 Way Road",
                                                   "Small 4 Lane 1 Way Road", "HighwayRamp")
        for s in self.segs:
            if s["id"] in out or not oneway(s):
                continue
            # depth-first along the traffic, back to s's start node
            stack = [(s["b"], self.length[s["id"]], [s["id"]])]
            found = None
            while stack and found is None:
                n, L, path = stack.pop()
                for t in leaving[n]:
                    if t["id"] in path or self.base[t["id"]] != self.base[s["id"]]:
                        continue
                    Lt = L + self.length[t["id"]]
                    if Lt > RING_MAX * self.scale:
                        continue
                    if t["b"] == s["a"]:
                        if self.round(path + [t["id"]]):
                            found = path + [t["id"]]
                            break
                        continue
                    if len(path) < 24:
                        stack.append((t["b"], Lt, path + [t["id"]]))
            if found:
                ring = frozenset(found)
                for sid in found:
                    out[sid] = ring
        self._rings = out
        return out

    def round(self, sids):
        """Whether a loop of pieces is round, as a roundabout is: every point of it within
        RING_ROUND of the same distance from its middle, and that distance under RING_RADIUS
        times the map's scale."""
        cn = _cn()
        P = np.concatenate([cn.bezier(self.byid[i]["bez"], 9)[:, [0, 2]] for i in sids])
        r = np.hypot(*(P - P.mean(axis=0)).T)
        return r.mean() < RING_RADIUS * self.scale and r.max() < RING_ROUND * r.min()


# ---------------------------------------------------------------- false alarms

def shown_back(net, s):
    """kerb_back of a piece as the game shows it: the end of a piece at a junction of three or
    more is drawn over by the junction, out to about the widest road's half width there plus
    KERB_JUNCTION, and a pinch inside that isn't seen (Webb St, Cooper St on the 1.2x map: 1.2
    to 6 m, clean in the game). 0 for track and for a tunnel, whose kerb isn't drawn."""
    import corners
    if net.base[s["id"]] == "Train Track" or net.kind[s["id"]] == "tunnel":
        return 0.0

    def trim(nid):
        if len(net.at[nid]) < 3:
            return 0.0
        return max(corners.half_width(t["prefab"]) for t in net.at[nid]) + KERB_JUNCTION
    return kerb_back(game_curve(s), corners.half_width(s["prefab"]), (trim(s["a"]), trim(s["b"])))


def game_curve(s):
    """Piece s with the curve the game draws. Since 11 December 2026 check_net.load_xml reads a
    Move It file's pieces on the game's curve (NetSegment.CalculateMiddlePoints from the two end
    directions, with the game's rise at each end), so they and a game dump's pieces are returned
    as they are. Only a piece read with load_xml(curve="saved"), the quadratic through the saved
    position, is redrawn here, in plan (corners._middle) with the height running straight."""
    if s.get("curve") != "saved":
        return s
    import corners
    A, B, C = (np.asarray(p, float) for p in (s["bez"][0], s["bez"][3], s["control"]))
    sd, ed = (C - A)[[0, 2]], (C - B)[[0, 2]]
    if min(np.hypot(*sd), np.hypot(*ed)) < 1e-9:
        return s
    m1, m2 = corners._middle(A[[0, 2]], sd / np.hypot(*sd), B[[0, 2]], ed / np.hypot(*ed))
    out = dict(s)
    out["bez"] = [A.tolist(), [m1[0], A[1] + (B[1] - A[1]) / 3, m1[1]],
                  [m2[0], A[1] + 2 * (B[1] - A[1]) / 3, m2[1]], B.tolist()]
    return out


def drop_false(problems, net):
    """The problems without the false alarms the module's notes describe. An "overlap" between
    two pieces of one line a short piece or two apart is a bend, and a bend is the kink check's:
    under NEAR_FOLD it is nothing; from there to NEAR_ROUND the game draws it whole unless a
    kerb pinches (shown_back over KINK_BACK), and a pinch is reported once, as a kink at the
    pinched piece ("kerb pinches", judge_kinks), which is added here where check_net raised no
    kink on that piece. (Until 8 December 2026 such a bend counted as an overlap, beside the
    kink where there was one: 8 of 16 on true scale residential were the same bend counted
    under both names, and the other 8 a pinch reported as two streets overlapping.) Over
    NEAR_ROUND the line folds back on itself and stays an overlap."""
    cn = _cn()
    rings = net.rings()
    kinked = {i for p in problems if p["type"] == "kink" for i in p.get("segments", [])}
    keep, pinched = [], {}
    for p in problems:
        sids = [i for i in p.get("segments", []) if i in net.byid]
        if p["type"] == "kink" and len(sids) == 1 and sids[0] in rings:
            continue
        if p["type"] == "overlap" and len(sids) == 2:
            a, b = net.byid[sids[0]], net.byid[sids[1]]
            if a["id"] in rings and rings.get(b["id"]) == rings[a["id"]]:
                continue
            if net.runs_on(a, b, NEAR_JOIN, NEAR_FOLD):
                continue
            mid = net.between(a, b, NEAR_JOIN)
            if mid is not None and net.runs_on(a, b, NEAR_JOIN, NEAR_ROUND):
                for t in [a, b] + mid:
                    if shown_back(net, t) > KINK_BACK:
                        pinched[t["id"]] = t
                continue
        keep.append(p)
    # every other piece whose shown kerb folds back, wherever it is: until 10 December 2026
    # only the pieces check_net flagged by angle, or a bend's pieces above, were read, and
    # about 28 pinched pieces on true scale residential were never judged
    for t in net.segs:
        if t["id"] not in pinched and shown_back(net, t) > KINK_BACK:
            pinched[t["id"]] = t
    for i, t in pinched.items():
        if i in kinked or i in rings:
            continue
        m = cn.bezier(t["bez"], 3)[1]
        turn = cn.angle(cn.end_dir(t["bez"], True), -cn.end_dir(t["bez"], False))
        keep.append({"type": "kink", "x": float(m[0]), "z": float(m[2]), "angle": round(turn),
                     "pieces": [t["prefab"]], "segments": [i]})
    return keep


# ---------------------------------------------------------------- kinks and long cuts, against the real lines

def along(s, nid, L):
    """The point (x, z) at plan distance L along segment s from its node nid (its far end if the
    piece is shorter)."""
    cn = _cn()
    P = cn.bezier(s["bez"], 64)[:, [0, 2]]
    if s["b"] == nid:
        P = P[::-1]
    d = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    return np.array([np.interp(min(L, d[-1]), d, P[:, 0]), np.interp(min(L, d[-1]), d, P[:, 1])])


def real_chord(ref, p0, want, L, rail, ways=None):
    """From the real sample p0 (x, z), the vector to the real sample of the mode L (+-2 m) away
    whose direction is nearest want, or None. Matching by direction means the real ways' splits
    at a junction don't matter. ways, if given, are the only real ways (indices) it may end on."""
    cn = _cn()
    best = None
    for k in ref.tree[rail].query_ball_point(p0, L + 2.0 * ref.scale):
        j = ref.idx[rail][k]
        if ways is not None and ref.way[j] not in ways:
            continue
        v = np.array([ref.x[j] - p0[0], ref.z[j] - p0[1]])
        if abs(math.hypot(*v) - L) > 2.0 * ref.scale:
            continue
        a = cn.angle(v, want)
        if best is None or a < best[0]:
            best = (a, v)
    return None if best is None else best[1]


def real_ways(src, s, nid, L, rail):
    """The real ways piece s follows out of its node nid: those of the real samples running the
    piece's way (RealRef.aligned, OsmLines.aligned) nearest it within REAL_KINK_NEAR, at a
    quarter, a half, once and one and a half times L along it."""
    out = set()
    for d in (0.25 * L, 0.5 * L, L, 1.5 * L):
        q = along(s, nid, d)
        t = along(s, nid, d + 1.0) - along(s, nid, max(d - 1.0, 0.0))
        if math.hypot(*t) < 1e-6:
            continue
        if isinstance(src, OsmLines):
            j = -1 if rail else src.aligned(q[0], q[1], t, REAL_KINK_NEAR)
        else:
            j = src.aligned(q[0], q[1], t[0], t[1], rail, REAL_KINK_NEAR)[0]
        if j >= 0:
            out.add(int(src.way[j]))
    return out


def real_tangent(ref, q, t, rail, within):
    """The real line's direction near q (x, z): the principal direction of the samples of the
    nearest real way of the mode, within KINK_TAN of its nearest sample, turned to run along t.
    None where no real line is within `within`."""
    j = ref.near(q[0], q[1], rail, within)[0]
    if j < 0:
        return None
    m = (ref.way == ref.way[j]) & (np.hypot(ref.x - ref.x[j], ref.z - ref.z[j]) <= KINK_TAN * ref.scale)
    X = np.stack([ref.x[m], ref.z[m]], 1)
    if len(X) < 2:
        return None
    v = np.linalg.svd(X - X.mean(axis=0))[2][0]
    return v if v @ np.asarray(t, float) >= 0 else -v


def real_tangent_beyond(ref, q, t, rail, within):
    """The real line's direction just beyond q (x, z) on the side t points to: the principal
    direction of the samples there (within KINK_TAN of q, at least KINK_BEYOND of them along t)
    of the real way of the mode that runs most nearly along t (within KINK_ALONG of it), turned
    to run along t. None where no real way within `within` of q runs on that side."""
    q, t = np.asarray(q, float), np.asarray(t, float)
    near = ref.tree[rail].query_ball_point(q, KINK_TAN * ref.scale)
    if not near:
        return None
    js = np.asarray(ref.idx[rail])[near]
    best = None
    for w in np.unique(ref.way[js]):
        X = np.stack([ref.x[js[ref.way[js] == w]], ref.z[js[ref.way[js] == w]]], 1)
        if np.hypot(*(X - q).T).min() > within * ref.scale:
            continue
        X = X[(X - q) @ t >= 0.0]
        if len(X) < 2 or np.ptp((X - q) @ t) < KINK_BEYOND * ref.scale:
            continue
        v = np.linalg.svd(X - X.mean(axis=0))[2][0]
        v = v if v @ t >= 0 else -v
        a = _cn().angle(v, t)
        if a > KINK_ALONG:
            continue
        if best is None or a < best[0]:
            best = (a, v)
    return None if best is None else best[1]


def real_heading(src, q, t, rail):
    """The direction of the real line a piece follows at its end q (x, z), where the piece
    itself runs along t: of the real samples of the mode within KINK_END_NEAR of q, each with
    the direction of its own way there (between its neighbours on that way, 4 m), the direction nearest
    t, turned to run along t. None where there is no real line near. real_tangent takes the
    nearest way whatever its direction, and at a junction that is often the cross street."""
    import structure
    q, t = np.asarray(q, float), np.asarray(t, float)
    near = src.tree[rail].query_ball_point(q, KINK_END_NEAR * src.scale)
    if not near:
        return None
    js = np.asarray(src.idx[rail])[near]
    # each sample's direction from its neighbours on its own way (they are stored way by way)
    lo, hi = np.maximum(js - 1, 0), np.minimum(js + 1, len(src.x) - 1)
    lo, hi = np.where(src.way[lo] == src.way[js], lo, js), np.where(src.way[hi] == src.way[js], hi, js)
    V = np.stack([src.x[hi] - src.x[lo], src.z[hi] - src.z[lo]], 1)
    n = np.hypot(V[:, 0], V[:, 1])
    if not (n > 1e-6).any():
        return None
    V = V[n > 1e-6] / n[n > 1e-6][:, None]
    d = V @ (t / max(math.hypot(*t), 1e-9))
    k = int(np.argmax(np.abs(d)))
    if abs(d[k]) < structure.ALIGN:
        return None         # nothing near runs the piece's way: a cross street is no reference
    return V[k] if d[k] >= 0 else -V[k]


def kerb_back(s, half_width, trim=(0.0, 0.0)):
    """How far (metres) the worse kerb of piece s, its centre line offset half_width to either
    side, runs backwards against the centre line: over 0 the inner corner pinches or folds.
    trim (metres at the a end, at the b end) leaves out what a junction there draws over."""
    b = np.asarray(s["bez"], float)[:, [0, 2]]
    t = np.linspace(0.0, 1.0, 129)[:, None]
    P = (1 - t) ** 3 * b[0] + 3 * (1 - t) ** 2 * t * b[1] + 3 * (1 - t) * t ** 2 * b[2] + t ** 3 * b[3]
    D = 3 * (1 - t) ** 2 * (b[1] - b[0]) + 6 * (1 - t) * t * (b[2] - b[1]) + 3 * t ** 2 * (b[3] - b[2])
    T = D / np.maximum(np.hypot(D[:, 0], D[:, 1]), 1e-12)[:, None]
    N = np.stack([-T[:, 1], T[:, 0]], 1)
    Tm = T[1:] + T[:-1]
    Tm /= np.maximum(np.hypot(Tm[:, 0], Tm[:, 1]), 1e-12)[:, None]
    d = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
    mid = (d[1:] + d[:-1]) / 2
    shown = (mid >= trim[0]) & (mid <= d[-1] - trim[1])
    worst = 0.0
    for sign in (1.0, -1.0):
        step = (np.diff(P + sign * half_width * N, axis=0) * Tm).sum(1)
        worst = max(worst, float(-step[(step < 0) & shown].sum()))
    return worst


class OsmLines:
    """The OpenStreetMap roads (OsmNet) resampled every OSM_KINK_STEP, with the attributes
    real_chord and real_tangent read from a RealRef (roads only), for the streets structure.json
    leaves out: it holds only the ways the default build uses, so a version's tertiary and
    residential streets had nothing to be compared with and every bend of theirs counted."""
    def __init__(self, osm):
        from scipy.spatial import cKDTree
        self.scale = osm.scale
        step = OSM_KINK_STEP * osm.scale
        xs, zs, ws = [], [], []
        for i, P in enumerate(osm.xz):
            if len(P) < 2 or not osm.road[i]:
                continue
            d = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
            s = np.linspace(0.0, d[-1], max(2, int(math.ceil(d[-1] / step)) + 1))
            xs.append(np.interp(s, d, P[:, 0])); zs.append(np.interp(s, d, P[:, 1])); ws.append(np.full(len(s), i))
        self.x, self.z, self.way = np.concatenate(xs), np.concatenate(zs), np.concatenate(ws)
        self.idx = {False: np.arange(len(self.x))}
        self.tree = {False: cKDTree(np.stack([self.x, self.z], 1))}

    def aligned(self, x, z, t, within, not_way=-1):
        """The nearest sample to (x, z) within `within` real metres whose way runs along t there
        (structure.ALIGN) and is not not_way, or -1."""
        import structure
        t = np.asarray(t, float) / max(math.hypot(*t), 1e-9)
        best, bd = -1, math.inf
        for j in self.tree[False].query_ball_point([x, z], within * self.scale):
            if self.way[j] == not_way:
                continue
            lo = j - 1 if j > 0 and self.way[j - 1] == self.way[j] else j
            hi = j + 1 if j + 1 < len(self.x) and self.way[j + 1] == self.way[j] else j
            v = np.array([self.x[hi] - self.x[lo], self.z[hi] - self.z[lo]])
            n = math.hypot(*v)
            if n < 1e-6 or abs(float(v @ t)) / n < structure.ALIGN:
                continue
            d = math.hypot(self.x[j] - x, self.z[j] - z)
            if d < bd:
                best, bd = j, d
        return best

    def near(self, x, z, rail, within):
        x, z = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(z, float))
        if rail:
            return np.full(len(x), -1)
        d, j = self.tree[False].query(np.stack([x, z], 1), distance_upper_bound=within * self.scale)
        return np.where(np.isfinite(d), np.minimum(j, len(self.x) - 1), -1)


_OSM_LINES = {}


def osm_lines(the_map):
    if the_map is None:
        return None
    if the_map.name not in _OSM_LINES:
        osm = osm_net(the_map)
        _OSM_LINES[the_map.name] = OsmLines(osm) if osm.ok else None
    return _OSM_LINES[the_map.name]


def judge_kinks(problems, net, ref):
    """Kinks the real line has too are listed, not counted. Two pieces meeting: the bend on
    KINK_CHORD chords against the real bend on the same chords from the real line at the node;
    it counts if sharper by more than check_net's KINK_ROAD (KINK_RAIL for track). One piece
    turning: its turn against the real line's turn between its two ends; it counts if sharper
    by more than KINK_ROAD. The real line is structure.json's, or for a street it doesn't have,
    OpenStreetMap's (OsmLines). Whatever the real road does, a kink counts where one of its
    pieces bends tighter than its own half width (mean radius) or its kerb runs backwards over
    KINK_BACK (kerb_back): the inner corner pinches or folds, which looks wrong in the game.
    Where no real line is near, it counts."""
    cn = _cn()
    import corners
    if ref is None or ref.tree is None:
        return problems
    osm = osm_lines(ref.map)
    out, listed = [], 0
    for p in problems:
        sids = [i for i in p.get("segments", []) if i in net.byid]
        if p["type"] != "kink" or not sids:
            out.append(p)
            continue
        ss = [net.byid[i] for i in sids]
        rail = all(net.base[s["id"]] == "Train Track" for s in ss)
        seen = [s for s in ss if net.kind[s["id"]] != "tunnel"]     # a tunnel's kerb isn't drawn
        if not rail and seen:
            back = max(shown_back(net, s) for s in seen)
            if back > KINK_BACK:
                p.update(why="kerb pinches", back=round(back, 1))
                out.append(p)
                continue
        if len(ss) == 2:
            nid = ({ss[0]["a"], ss[0]["b"]} & {ss[1]["a"], ss[1]["b"]} or {None}).pop()
            if nid is None:
                out.append(p)
                continue
            n0 = net.pos(nid, ss[0])[[0, 2]]
            src = ref
            j = ref.near(n0[0], n0[1], rail, REAL_KINK_NEAR)[0]
            if j < 0 and osm is not None and not rail:
                src = osm
                j = osm.near(n0[0], n0[1], rail, REAL_KINK_NEAR)[0]
            if j < 0:
                out.append(p)
                continue
            L = KINK_CHORD * src.scale
            # a dead-end stub shorter than the chord is measured on its own length, and the real
            # line with it: Pelorous Street's last 8.3 m turn 40 degrees in OpenStreetMap as in
            # the build, and with no real sample 10 m on there was nothing to compare with
            for s in ss:
                far = s["b"] if s["a"] == nid else s["a"]
                if len(net.at[far]) == 1:
                    L = min(L, max(net.length[s["id"]], 0.5 * L))
            c = [along(s, nid, L) - n0 for s in ss]
            built = 180.0 - cn.angle(c[0], c[1])
            if built >= 180.0 - KINK_FOLD:
                # the two pieces leave the node nearly together: their meshes lie over each other
                # near it whatever the real road does (a real junction there is a different shape)
                p.update(why="pieces fold over each other")
                out.append(p)
                continue
            # The real bend is the sharpest, turning the same way, on the same chords from any
            # real sample within REAL_KINK_NEAR of the node. Until 8 December 2026 it was read
            # from the one real sample nearest the node; but the build rounds a corner, moves a
            # line or opens a tight bend out, so the node sits 5 to 12 m from the real corner,
            # and chords from the nearest sample ran along one leg of it (Mount Street,
            # -4132,-2107: real 11 read, 68 at the real corner 13.6 m away, built 43).
            # Away from the nearest sample each chord must end on a real way its own piece
            # follows (real_ways): beside a slip road's merge the motorway and the slip road
            # leave any sample at an angle, which is not a bend in either
            way = np.sign(c[0][0] * c[1][1] - c[0][1] * c[1][0])
            own = [real_ways(src, s, nid, L, rail) for s in ss]
            real = None
            for k in src.tree[rail].query_ball_point(n0, REAL_KINK_NEAR * src.scale):
                jk = src.idx[rail][k]
                if jk != j and not (own[0] and own[1]):
                    continue
                p0 = np.array([src.x[jk], src.z[jk]])
                r = [real_chord(src, p0, ci, L, rail, None if jk == j else w) for ci, w in zip(c, own)]
                # no real line either way, or both chords matched to one real direction (a real
                # bend of 180 that nothing can be sharper than): no real reference there
                if r[0] is None or r[1] is None or cn.angle(r[0], r[1]) < REAL_SAME:
                    continue
                if jk != j and np.sign(r[0][0] * r[1][1] - r[0][1] * r[1][0]) != way:
                    continue
                real = max(real or 0.0, 180.0 - cn.angle(r[0], r[1]))
            if real is None:
                out.append(p)       # no real reference, so it counts
                continue
            p.update(real=round(real), excess=round(built - real))
            if built - real > (cn.KINK_RAIL if rail else cn.KINK_ROAD):
                out.append(p)
            else:
                listed += 1
        else:
            s = ss[0]
            turn = p.get("angle", 0.0)
            length = net.length[s["id"]]
            radius = length / max(math.radians(turn), 1e-6)
            if radius < corners.half_width(s["prefab"]):
                p.update(radius=round(radius, 1))
                out.append(p)
                continue
            A, B = net.pos(s["a"], s)[[0, 2]], net.pos(s["b"], s)[[0, 2]]
            ta = net.dir_at(s, s["a"])
            tb = -net.dir_at(s, s["b"])
            src = ref
            ra = real_tangent(ref, A, ta, rail, REAL_KINK_NEAR)
            rb = real_tangent(ref, B, tb, rail, REAL_KINK_NEAR)
            if (ra is None or rb is None) and osm is not None and not rail:
                src = osm
                ra = real_tangent(osm, A, ta, rail, REAL_KINK_NEAR)
                rb = real_tangent(osm, B, tb, rail, REAL_KINK_NEAR)
            if ra is None or rb is None:
                out.append(p)
                continue
            real = cn.angle(ra, rb)
            if turn - real > cn.KINK_ROAD and not rail:
                # real_tangent takes the real line's direction from its samples on both sides of
                # each end, so where the real road turns a corner at or just inside an end (a
                # street corner, or the join of two OpenStreetMap ways), half the corner is
                # missing from the real turn: Upper Lewisville Terrace leaves Lewisville Terrace
                # at 68 degrees (-4307,-912, true scale), the piece round it turns 66, and the
                # real turn read 27. So the real line is also read arriving at the piece (its
                # samples before the first end) and leaving it (those after the second), and
                # the piece counts only where it is sharper than both readings
                # (only at an end where the line carries on alone: at a junction the line
                # beyond may be another street's)
                ra2 = real_tangent_beyond(src, A, -ta, rail, REAL_KINK_NEAR) if len(net.at[s["a"]]) == 2 else None
                rb2 = real_tangent_beyond(src, B, tb, rail, REAL_KINK_NEAR) if len(net.at[s["b"]]) == 2 else None
                real = max(real, cn.angle(ra if ra2 is None else -ra2, rb if rb2 is None else rb2))
                # and at an end where other streets meet, or where the line has been moved, the
                # nearest real way is often not the piece's own: there the real line is the one
                # near the end that runs most nearly the piece's way (Manchester Terrace into
                # two four-way junctions, -2656,-5810: the real street turns 108 and 89, the
                # pieces 79 and 74, and the cross streets read 24)
                ra3, rb3 = real_heading(src, A, ta, rail), real_heading(src, B, tb, rail)
                if ra3 is not None and rb3 is not None:
                    real = max(real, cn.angle(ra3, rb3))
            p.update(real=round(real), excess=round(turn - real))
            if turn - real > cn.KINK_ROAD:
                out.append(p)
            else:
                listed += 1
    if listed:
        print(f"  kinks the real road has too (not counted): {listed}")
    return out


def merge_covers(net, s, nid, cut):
    """Whether the step a long cut on a grade leaves at the inner corner of piece s (F3 in
    judge_longcuts) lies under the carriageway s merges with, so nothing shows: the piece at node
    nid that leaves it nearest s's direction (the merge partner) is wider than s, the inner
    corner of s's cut (cut along s, s's half width out towards the partner) lies within the
    partner's half width of its centre line, and the partner's road there is within WEDGE_MAX of
    s's own height at the cut. The game draws the junction level at the node out to the cut and
    s from there on its grade; where that edge lies inside the wider carriageway's surface at
    s's own height, the carriageway covers it. The 8 December 2026 survey saw clean merges in the
    game where F3 said 2.3 and 1.2 m (true scale -2738,754 and -3738,-444, survey 031 and 004;
    triage A 96, 98, 103). Where the carriageway at the corner is more than WEDGE_MAX above or
    below s, the edge shows, and the step counts as before: the on-ramp at -2738,754 as built on
    11 December, whose corner lies 2 m from SH1's deck's centre line with the deck 4.6 m above
    it. Two pieces of one width forking at a shallow angle (Ngauranga's elevated ramps,
    -612,3065; Tarawera Road, -1245,4264) are not a merge into a wider surface, and stay judged
    by the step."""
    cn = _cn()
    import corners
    others = [t for t in net.at[nid] if t is not s]
    if not others:
        return False
    d0 = net.dir_at(s, nid)
    t = min(others, key=lambda t: cn.angle(d0, net.dir_at(t, nid)))
    hs, ht = corners.half_width(s["prefab"]), corners.half_width(t["prefab"])
    if ht <= hs:
        return False
    P = cn.bezier(s["bez"], 64)
    if s["b"] == nid:
        P = P[::-1]
    d = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P[:, [0, 2]], axis=0).T))])
    L = min(cut, d[-1])
    c = np.array([np.interp(L, d, P[:, k]) for k in range(3)])
    k = min(int(np.searchsorted(d, L)), len(P) - 1)
    tan = P[min(k + 1, len(P) - 1), [0, 2]] - P[max(k - 1, 0), [0, 2]]
    n = math.hypot(*tan)
    if n < 1e-9:
        return False
    nrm = np.array([-tan[1], tan[0]]) / n
    Q = cn.bezier(t["bez"], 64)
    j0 = int(np.argmin(np.hypot(Q[:, 0] - c[0], Q[:, 2] - c[2])))
    side = 1.0 if nrm @ (Q[j0, [0, 2]] - c[[0, 2]]) >= 0 else -1.0
    corner = c[[0, 2]] + side * hs * nrm
    dq = np.hypot(Q[:, 0] - corner[0], Q[:, 2] - corner[1])
    j = int(np.argmin(dq))
    return bool(dq[j] < ht and abs(Q[j, 1] - c[1]) <= WEDGE_MAX)


def judge_longcuts(problems, net, ref):
    """Long cuts that matter. A long junction at a real shallow merge is faithful and works, so
    a longcut counts only where (F1 aside) it (F2) takes another line's node into the stretched
    junction, (F3) leaves a step over WEDGE_MAX at its inner corner on a grade (|dy| x s(f), the
    smoothstep of the share of the piece the cut takes), or (R1) the build meets at a much
    shallower angle than the real roads (LC_CHORDS, LC_ANGLE_SLACK). (F1) A piece the cuts eat
    whole is check_net's "short" already, so it is listed here. The rest are listed."""
    cn = _cn()
    import corners
    out, listed, swallowed = [], 0, 0
    for p in problems:
        if p["type"] != "longcut" or "node" not in p:
            out.append(p)
            continue
        s = net.byid.get(p["segments"][0])
        nid = p["node"]
        if s is None:
            out.append(p)
            continue
        # F1 cuts off where check_net's short count does, so a piece with 1 to 2 m left is not
        # dropped from both
        if p.get("span", 99.0) < _cn().short_limit(s["prefab"]):
            swallowed += 1
            listed += 1
            continue
        why = None
        # F4: a near-swallowed piece meeting another tangentially at the node
        if p.get("theta", 180.0) < LC_TANGENT and p.get("span", 99.0) < LC_NEAR_SPAN:
            why = f"nearly swallowed, meets at {p['theta']:.1f} deg"
        # F3: the step a cut on a grade leaves
        f = min(1.0, p["real_cut"] / max(p["len"], 1e-6))
        step = p["dy"] * (3 * f * f - 2 * f ** 3)
        if why is None and step > WEDGE_MAX and not merge_covers(net, s, nid, p["real_cut"]):
            why = f"step {step:.1f} m"
        # F2: another line's node inside the cut part
        if why is None:
            P = cn.bezier(s["bez"], 32)
            if s["b"] == nid:
                P = P[::-1]
            d = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P[:, [0, 2]], axis=0).T))])
            Q = P[d <= p["real_cut"]]
            # the junction's own pieces and the next piece along each of them (a line's own
            # next node is not another line)
            here = {t["a"] for t in net.at[nid]} | {t["b"] for t in net.at[nid]}
            here |= {m for n_ in list(here) for t in net.at[n_] for m in (t["a"], t["b"])}
            reach = corners.half_width(s["prefab"]) + LC_EAT_PAD
            for m, n in net.nodes.items():
                if m in here or m not in net.at:
                    continue
                q = np.asarray(n["pos"], float)
                if abs(q[0] - P[0, 0]) > p["real_cut"] + reach or abs(q[2] - P[0, 2]) > p["real_cut"] + reach:
                    continue
                dd = np.hypot(Q[:, 0] - q[0], Q[:, 2] - q[2])
                k = int(np.argmin(dd))
                if dd[k] < reach and abs(Q[k, 1] - q[1]) < LC_EAT_DY:
                    why = "takes in another line's node"
                    break
        # R1: much shallower than the real merge
        if why is None and ref is not None and ref.tree is not None:
            rail = net.base[s["id"]] == "Train Track"
            n0 = net.pos(nid, s)[[0, 2]]
            others = [t for t in net.at[nid] if t is not s]
            j = ref.near(n0[0], n0[1], rail, REAL_KINK_NEAR)[0]
            if others and j >= 0:
                d0 = net.dir_at(s, nid)
                t = min(others, key=lambda t: cn.angle(d0, net.dir_at(t, nid)))
                # the merge is the piece and the neighbour nearest its direction. Where those
                # two meet too squarely to make a long cut between them (corners.straight_cut
                # under half of LONG_CUT), the cut is another leg's doing at a wide junction and
                # there is no merge angle to compare: Bowen Street into Lambton Quay and
                # Whitmore Street, five legs, the nearest at 40 degrees (-3596,-1064)
                if corners.straight_cut(corners.half_width(s["prefab"]), corners.half_width(t["prefab"]),
                                        cn.angle(d0, net.dir_at(t, nid))) < corners.LONG_CUT / 2:
                    others = []
            if others and j >= 0:
                p0 = np.array([ref.x[j], ref.z[j]])
                shallow = []
                for L, slack in zip(LC_CHORDS, LC_ANGLE_SLACK):
                    # on a piece shorter than the chord, built and real are both measured on
                    # the length there is
                    L = min(L * ref.scale, net.length[s["id"]], net.length[t["id"]])
                    qa, qb = along(s, nid, L), along(t, nid, L)
                    ca, cb = qa - n0, qb - n0
                    # the real chords run along each piece's own real way: to the real sample
                    # running the piece's way nearest the built chord's end, from two different
                    # real ways (a merge is two ways; where they lie together at the node both
                    # chords snapped to one)
                    ta_ = qa - along(s, nid, max(L - 2.0 * ref.scale, 0.0))
                    tb_ = qb - along(t, nid, max(L - 2.0 * ref.scale, 0.0))
                    ya_ = float(net.pos(nid, s)[1])
                    ends = ref.aligned_pair(qa, ta_, rail, ya_, qb, tb_, rail, ya_, REAL_KINK_NEAR)
                    if ends[0] >= 0 and ends[1] >= 0:
                        ra = np.array([ref.x[ends[0]], ref.z[ends[0]]]) - p0
                        rb = np.array([ref.x[ends[1]], ref.z[ends[1]]]) - p0
                    else:
                        ra, rb = real_chord(ref, p0, ca, L, rail), real_chord(ref, p0, cb, L, rail)
                        if ra is None or rb is None:
                            shallow.append(False)
                            continue
                        if cn.angle(ra, rb) < REAL_SAME:
                            # both built chords matched to one real direction: no real merge to
                            # compare with (a real angle of 0 nothing can be shallower than)
                            shallow.append(True)
                            continue
                    shallow.append(cn.angle(ca, cb) < cn.angle(ra, rb) - slack)
                if all(shallow):
                    why = "shallower than the real merge"
        if why:
            p["why"] = why
            out.append(p)
        else:
            listed += 1
    if listed:
        print(f"  long merges the real road has too (not counted): {listed} (of them swallowed, see short: {swallowed})")
    return out


# ---------------------------------------------------------------- tunnel ends

def portals(net):
    out = []
    for nid, ss in net.at.items():
        kinds = [net.kind[s["id"]] for s in ss]
        tun = [s for s, k in zip(ss, kinds) if k == "tunnel"]
        p = net.pos(nid, ss[0])
        if tun:
            if len(ss) == 1:
                if max(abs(p[0]), abs(p[2])) < EDGE:
                    out.append({"type": "portal", "x": float(p[0]), "z": float(p[2]), "why": "tunnel stops dead",
                                "pieces": [ss[0]["prefab"]], "segments": [ss[0]["id"]]})
                continue
            if "slope" not in kinds:
                bare = [s for s, k in zip(ss, kinds) if k not in ("tunnel", "slope")]
                if bare:
                    out.append({"type": "portal", "x": float(p[0]), "z": float(p[2]), "why": "tunnel meets "
                                + ", ".join(sorted({s["prefab"] for s in bare})),
                                "pieces": sorted({s["prefab"] for s in ss}), "segments": sorted(s["id"] for s in ss)})
        # a slope's start node is the tunnel mouth: it should lead into a tunnel (or, as a
        # short tunnel's two slopes did, another slope's mouth)
        for s, k in zip(ss, kinds):
            if k == "slope" and s["a"] == nid and not any(kk in ("tunnel", "slope") for t, kk in zip(ss, kinds)
                                                          if t is not s):
                out.append({"type": "portal", "x": float(p[0]), "z": float(p[2]), "why": "slope's mouth leads nowhere",
                            "pieces": sorted({t["prefab"] for t in ss}), "segments": sorted(t["id"] for t in ss)})
    return out


# ---------------------------------------------------------------- ramps at motorways

def real_join_angle(ref, p, dr):
    """The angle (0 to 90 degrees) at which the real link or street the ramp leaving node p in
    direction dr was built from meets its real motorway or trunk: of the real ways not motorway
    or trunk with an end within RAMP_NEAR of p, the one whose direction from that end (over
    RAMP_TAN samples) is nearest dr, against the nearest motorway or trunk within RAMP_MAIN_NEAR
    of that end. None where there is no such real link (the join is the build's own)."""
    cn = _cn()
    if ref is None or ref.tree is None:
        return None
    best = None
    for w in ref.ways:
        if w["mode"] != "road" or w["kind"] in MAIN_KINDS or w["n"] < 3:
            continue
        for end in (0, w["n"] - 1):
            if math.hypot(w["x"][end] - p[0], w["z"][end] - p[2]) > RAMP_NEAR * ref.scale:
                continue
            far = min(RAMP_TAN, w["n"] - 1) if end == 0 else max(w["n"] - 1 - RAMP_TAN, 0)
            d = np.array([w["x"][far] - w["x"][end], w["z"][far] - w["z"][end]])
            a = cn.angle(d, dr)
            if best is None or a < best[0]:
                best = (a, w["x"][end], w["z"][end], d)
    if best is None:
        return None
    _, ex, ez, d = best
    main = None
    for w in ref.ways:
        if w["mode"] != "road" or w["kind"] not in MAIN_KINDS:
            continue
        dist = np.hypot(w["x"] - ex, w["z"] - ez)
        k = int(np.argmin(dist))
        if dist[k] <= RAMP_MAIN_NEAR * ref.scale and (main is None or dist[k] < main[0]):
            a_, b_ = max(k - RAMP_TAN, 0), min(k + RAMP_TAN, w["n"] - 1)
            main = (dist[k], np.array([w["x"][b_] - w["x"][a_], w["z"][b_] - w["z"][a_]]))
    if main is None:
        return None
    a = cn.angle(d, main[1])
    return min(a, 180.0 - a)


def ramps(net, ref=None):
    cn = _cn()
    out = []
    listed = 0
    for nid, ss in net.at.items():
        mw = [s for s in ss if net.base[s["id"]] in MOTORWAY]
        # ramps, and streets where the motorway runs on through the node
        rp = [s for s in ss if net.base[s["id"]] in RAMP or (len(mw) >= 2 and net.base[s["id"]] in CITY)]
        if len(ss) < 3 or not mw or not rp:
            continue
        p = net.pos(nid, ss[0])
        for r in rp:
            dr = net.dir_at(r, nid)
            # alongside a motorway piece or another ramp going the same way (a merge, a diverge
            # or a split), or straight on from a motorway piece (the motorway becoming ramps)
            dev = min([cn.angle(dr, net.dir_at(q, nid)) for q in mw + rp if q is not r]
                      + [180.0 - cn.angle(dr, net.dir_at(m, nid)) for m in mw])
            if dev > RAMP_ANGLE:
                real = real_join_angle(ref, p, dr)
                if real is not None and dev - real <= RAMP_REAL_SLACK:
                    listed += 1
                    continue
                out.append({"type": "ramp", "x": float(p[0]), "z": float(p[2]), "angle": round(dev),
                            **({"real": round(real)} if real is not None else {}),
                            "pieces": sorted({s["prefab"] for s in mw} | {r["prefab"]}),
                            "segments": sorted({s["id"] for s in mw} | {r["id"]})})
    if listed:
        print(f"  ramp joins no sharper than the real join (not counted): {listed}")
    return out


# ---------------------------------------------------------------- too steep for the game

def real_dy(ref, A, B, rail=False):
    """The real climb from node position A to node position B: the surface of the nearest real
    line running along the piece's chord within TOOSTEEP_MATCH at each, or None."""
    if ref is None or ref.tree is None:
        return None
    t = (B - A)[[0, 2]]
    ja = ref.aligned(A[0], A[2], t[0], t[1], rail, TOOSTEEP_MATCH)[0]
    jb = ref.aligned(B[0], B[2], t[0], t[1], rail, TOOSTEEP_MATCH)[0]
    if ja < 0 or jb < 0 or not (np.isfinite(ref.surface[ja]) and np.isfinite(ref.surface[jb])):
        return None
    return float(ref.surface[jb] - ref.surface[ja])


def real_steep(ref, A, B):
    """Whether a steep street piece climbs as the real street does (within TOOSTEEP_REAL)."""
    r = real_dy(ref, A, B)
    return r is not None and abs((B[1] - A[1]) - r) <= TOOSTEEP_REAL


def too_steep(net, samples, ref=None, listed=None):
    out = []
    for s in net.segs:
        if net.base[s["id"]] not in CITY:
            continue
        A, B = net.pos(s["a"], s), net.pos(s["b"], s)
        L = math.hypot(B[0] - A[0], B[2] - A[2])
        if L < 1e-3:
            continue
        g = abs(B[1] - A[1]) / L
        if g > MAX_SLOPE + 0.005:
            if real_steep(ref, A, B):
                listed[0] += 1
                continue
            P = samples[s["id"]]
            m = P[len(P) // 2]
            out.append({"type": "toosteep", "x": float(m[0]), "z": float(m[2]), "grade": f"{g * 100:.1f}%",
                        "limit": f"{MAX_SLOPE * 100:.0f}%", "pieces": [s["prefab"]], "segments": [s["id"]]})
    return out


def walls(net, samples, runs=None):
    """wall: a ground road or street runs beside a lower ground piece that it isn't joined to,
    with less land between their edges than the lower piece levels (WALL_BAND, plus WALL_GRID
    for where the ground's points fall) and more than WALL_DY between their heights, for WALL_LEN
    or more. The game gives the land in a levelled band the lowest level asked of it, so the
    lower piece's band takes the ground from under the higher one's edge: the higher road is
    left standing on a wall the game can't draw, and the sky shows under it (seen under hillside
    streets on the 1.2x residential map, 6 December 2026). Where the real roads are as close
    there is a retaining wall, so it counts whatever the real place has. One finding for each
    pair of pieces, at the worst place: "between" is the land between the edges there and
    "higher" the height between the two roads. The worst place is where the height less the
    land between is greatest, and a wall no higher than WALL_COUNT there is printed and not
    returned, however high it is further along where there is more land between (walls 3.6 to
    4 m high where the two were furthest apart, 2.0 to 2.4 m at the worst place, showed no sky
    in the game; one 3.4 m at the worst place did). runs, if given, is a list
    that gets every wall's samples, counted or not: (higher piece, lower piece, the higher
    piece's points about every 2 m, [(point, land between, height), ...]), for wallpush.py."""
    cn = _cn()
    from scipy.spatial import cKDTree
    segs = [s for s in net.segs if net.kind[s["id"]] == "ground" and s["id"] in samples and len(samples[s["id"]]) >= 2]
    if not segs:
        return []
    hw = {s["id"]: cn.HALF_WIDTH.get(net.base[s["id"]], 8.0) for s in segs}
    road = {s["id"] for s in segs if net.base[s["id"]] in CITY + MOTORWAY + RAMP}
    def dense(P):
        """The piece's samples about every 2 m."""
        d = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2])))])
        sv = np.linspace(0.0, d[-1], max(2, int(d[-1] / 2.0) + 1))
        return np.stack([np.interp(sv, d, P[:, k]) for k in range(3)], 1), sv
    pts = {s["id"]: dense(np.asarray(samples[s["id"]], float)) for s in segs}
    ids = np.concatenate([np.full(len(pts[s["id"]][0]), i) for i, s in enumerate(segs)])
    allP = np.concatenate([pts[s["id"]][0] for s in segs])
    tree = cKDTree(allP[:, [0, 2]])
    widest = max(hw.values())
    near_nodes = {}
    def close_nodes(s):
        """The nodes of s and of the pieces that meet it."""
        if s["id"] not in near_nodes:
            near_nodes[s["id"]] = {n for e in (s["a"], s["b"]) for t in net.at[e] for n in (t["a"], t["b"])}
        return near_nodes[s["id"]]
    out = []
    for i, u in enumerate(segs):
        if u["id"] not in road:
            continue
        P, sv = pts[u["id"]]
        reach = hw[u["id"]] + widest + WALL_BAND + WALL_GRID
        found = defaultdict(list)       # lower piece -> (sample of u, land between, height)
        for k, hits in enumerate(tree.query_ball_point(P[:, [0, 2]], reach)):
            best = {}
            for h in hits:
                j = int(ids[h])
                if j == i:
                    continue
                dy = P[k, 1] - allP[h, 1]
                if dy <= WALL_DY:
                    continue
                g = math.hypot(P[k, 0] - allP[h, 0], P[k, 2] - allP[h, 2]) - hw[u["id"]] - hw[segs[j]["id"]]
                if g < best.get(j, (math.inf,))[0]:
                    best[j] = (g, dy)
            for j, (g, dy) in best.items():
                if -1.0 < g < WALL_BAND + WALL_GRID:
                    found[j].append((k, g, dy))
        for j, rows in found.items():
            v = segs[j]
            if {u["a"], u["b"]} & {v["a"], v["b"]}:
                continue
            shared = [net.pos(n)[[0, 2]] for n in close_nodes(u) & close_nodes(v)]
            rows = [r for r in rows if all(math.hypot(*(P[r[0], [0, 2]] - q)) > WALL_NODE + hw[u["id"]] for q in shared)]
            # the longest unbroken run of samples
            run, best_run = [], []
            for r in rows:
                run = run + [r] if run and r[0] == run[-1][0] + 1 else [r]
                if len(run) > len(best_run):
                    best_run = run
            if len(best_run) < 2 or sv[best_run[-1][0]] - sv[best_run[0][0]] < WALL_LEN - 1e-6:
                continue
            if runs is not None:
                runs.append((u, v, P, best_run))
            k, g, dy = max(best_run, key=lambda r: r[2] - r[1])
            out.append({"type": "wall", "x": float(P[k, 0]), "z": float(P[k, 2]), "between": round(max(g, 0.0), 1),
                        "higher": round(float(dy), 1), "length": round(float(sv[best_run[-1][0]] - sv[best_run[0][0]]), 1),
                        "pieces": [u["prefab"], v["prefab"]], "segments": [u["id"], v["id"]]})
    # the low ones are listed and not counted. (Until 8 December 2026 a low one within 80 m of a
    # counted one was returned as part of that wall. But check_net groups places by how far each
    # is from the first of its group, not from the counted wall, so some came out as places of
    # their own with no wall over WALL_COUNT in them: -961,4085 and -2297,-5681 on true scale
    # residential. The counted wall is reported with or without them)
    low = [w for w in out if w["higher"] <= WALL_COUNT]
    if low:
        print(f"  walls of {WALL_DY:g} to {WALL_COUNT:g} m, which the road's own side hides (not counted): {len(low)}")
        for w in sorted(low, key=lambda w: (-w["higher"], w["x"], w["z"])):
            print(f"    low wall at x {w['x']:7.0f}, z {w['z']:7.0f}  higher {w['higher']:.1f}, between {w['between']:.1f}, "
                  f"length {w['length']:.1f}  {' / '.join(w['pieces'])}")
    return [w for w in out if w["higher"] > WALL_COUNT]


# ---------------------------------------------------------------- pieces shorter than their junctions

def sim_net(net):
    """terrain_sim's picture of the network (nodes, segments and their kinds), made from the
    segments check_net has read, so it works on a game dump as well as on Move It files."""
    import terrain_sim as ts
    tnet = ts.Net.__new__(ts.Net)
    tnet.P = dict(ts.PARAMS)
    tnet.info, tnet.corner_cache, tnet.nodes, tnet.segs = {}, {}, {}, []
    for s in net.segs:
        for nid in (s["a"], s["b"]):
            if nid not in tnet.nodes:
                n = net.nodes.get(nid, {})
                flags = (n.get("flags") or "").replace(",", " ").split()
                tnet.nodes[nid] = {"id": nid, "pos": net.pos(nid, s), "prefab": n.get("prefab") or s["prefab"],
                                   "under": "Underground" in flags, "onground": "OnGround" in flags, "segs": []}
        bez = np.array(s["bez"], float)

        def flat(v):
            v = np.array([v[0], 0.0, v[2]])
            n = math.hypot(v[0], v[2]) or 1.0
            return v / n
        sd = flat(next((q - bez[0] for q in bez[1:] if math.hypot(*(q - bez[0])[[0, 2]]) > 1e-3), bez[3] - bez[0]))
        ed = flat(next((q - bez[3] for q in bez[2::-1] if math.hypot(*(q - bez[3])[[0, 2]]) > 1e-3), bez[0] - bez[3]))
        t = {"id": len(tnet.segs), "prefab": s["prefab"], "a": s["a"], "b": s["b"], "sd": sd, "ed": ed, "mine": s}
        tnet.segs.append(t)
        tnet.nodes[s["a"]]["segs"].append(t["id"]); tnet.nodes[s["b"]]["segs"].append(t["id"])
    for t in tnet.segs:
        t["info"] = tnet.info_of(t["prefab"])
    for n in tnet.nodes.values():
        n["info"] = tnet.info_of(n["prefab"])
        n["kind"] = tnet.node_kind(n)
    return tnet


def corner_span(tnet, t):
    """What the corners at its two ends leave of terrain_sim piece t (sim_net), measured a fifth
    of the half width either side of its centre (SPAN_EDGE), or None where neither end is a
    junction or a bend (nothing is cut)."""
    ka, kb = tnet.nodes[t["a"]]["kind"], tnet.nodes[t["b"]]["kind"]
    if ka not in ("junction", "bend") and kb not in ("junction", "bend"):
        return None
    da, db = t["sd"], t["ed"]
    # left at a is the physical left; right at b (looking back along the piece) is the same edge
    aL, _ = tnet.corner(t["id"], t["a"], True)
    aR, _ = tnet.corner(t["id"], t["a"], False)
    bL, _ = tnet.corner(t["id"], t["b"], True)
    bR, _ = tnet.corner(t["id"], t["b"], False)
    spans = []
    for near, far in ((aL, bR), (aR, bL)):
        spans.append(((far[0] - near[0]) * da[0] + (far[2] - near[2]) * da[2],
                      (near[0] - far[0]) * db[0] + (near[2] - far[2]) * db[2]))
    spans = ([SPAN_EDGE * e1 + (1 - SPAN_EDGE) * e2 for e1, e2 in zip(spans[0], spans[1])]
             + [SPAN_EDGE * e2 + (1 - SPAN_EDGE) * e1 for e1, e2 in zip(spans[0], spans[1])])
    return min(spans)


def corner_spans(segs, nodes, scale=1.0):
    """corner_span for every piece of a network given as check_net does (segs with id, a, b,
    prefab and bez; nodes {id: {pos, flags, prefab}}): {segment id: span, or None}."""
    tnet = sim_net(Network(segs, nodes, scale))
    return {t["mine"]["id"]: corner_span(tnet, t) for t in tnet.segs}


def short_pieces(net, samples, from_game=False, ref=None, listed=None):
    """Pieces the junctions at their ends leave less than SPAN_MIN of, from terrain_sim's copy
    of the game's corner rule (skipped for a game dump, whose lanes check_net reads instead).
    Also the corner form of the game's slope test, as toosteep."""
    tnet = sim_net(net)
    out = []
    for t in tnet.segs:
        s = t["mine"]
        span = corner_span(tnet, t)
        if span is None:
            continue
        A, B = tnet.nodes[t["a"]]["pos"], tnet.nodes[t["b"]]["pos"]
        P = samples[s["id"]]
        m = P[len(P) // 2]
        # pieces shorter than their junctions are reported by check_net's corner_faults
        # (corners.py), which reads the game's node types; this copy used to report them twice
        # the road between the corners climbs the whole height between the nodes, since each
        # corner takes its node's height
        dy = abs(B[1] - A[1])
        if net.base[s["id"]] in CITY and span >= SPAN_MIN and dy > STEP_MIN:
            g = dy / span
            # the real street's climb over the same span: its grade between the two nodes times
            # the span. The node-to-node climb nearly always matches while node heights come
            # from the real surface, so it can't tell a step squeezed between the corners
            # (Cashmere Avenue, -2189,2822: 2.8 m in 4.5 m on a 10% street)
            r = real_dy(ref, A, B)
            L_ = math.hypot(B[0] - A[0], B[2] - A[2])
            faithful = (r is not None and L_ > 1e-3
                        and abs((B[1] - A[1]) - r * span / L_) <= TOOSTEEP_REAL)
            if g > 2 * MAX_SLOPE + 0.01 and faithful:
                listed[0] += 1
            elif g > 2 * MAX_SLOPE + 0.01:
                out.append({"type": "toosteep", "x": float(m[0]), "z": float(m[2]), "grade": f"{g * 100:.1f}%",
                            "limit": f"{2 * MAX_SLOPE * 100:.0f}% corner to corner", "pieces": [s["prefab"]],
                            "segments": [s["id"]], "climb": round(float(B[1] - A[1]), 2), "span": round(float(span), 1),
                            "length": round(float(L_), 1)})
    return out


# ---------------------------------------------------------------- the real place

_REF = {}
BRIDGE_NEAR = 8.0    # a real bridge of another way this close (real metres) to a built point passes
                     # over it (half a deck's width and the deck's own spread, ELEV_NEAR)...
BRIDGE_DY = 2.0      # ...and a real height this close to its deck is that deck read through, not the
                     # line under it (ELEV_REAL)


def real_ref(the_map):
    """The RealRef of a maps.Map, made once per run."""
    if the_map.name not in _REF:
        _REF[the_map.name] = RealRef(the_map)
    return _REF[the_map.name]


class RealRef:
    """The real roads and railways on a map, from structure.json (the OSM ways the build uses,
    every 2 m, with their LiDAR class and surface height, moved onto the map), and the LiDAR
    bare-earth DEM (surface.py) at any built point, in game heights. Heights are never scaled.
    Distances given to the lookups are in real metres; they are scaled to the map here."""
    def __init__(self, the_map):
        import os
        from scipy.spatial import cKDTree
        import structure
        self.map = the_map
        self.scale = the_map.scale
        self.frame = the_map.frame(the_map.natural)
        path = os.path.join(_cn().game.ROOT, STRUCTURE)
        self.ways = structure.load_json(path, self.frame) if os.path.exists(path) else []
        self._dem = None
        if not self.ways:
            self.tree = None
            return
        w = self.ways
        self.x = np.concatenate([v["x"] for v in w]); self.z = np.concatenate([v["z"] for v in w])
        self.surface = np.concatenate([v["surface"] for v in w])
        self.ground = np.concatenate([v["ground"] for v in w])
        self.cls = np.concatenate([v["cls"] for v in w])
        self.rail = np.concatenate([np.full(v["n"], v["mode"] != "road") for v in w])
        self.way = np.concatenate([np.full(v["n"], i) for i, v in enumerate(w)])
        self.tang = np.concatenate([np.stack(structure.tangents(v["x"], v["z"]), 1) for v in w])
        self.idx = {m: np.nonzero(self.rail == m)[0] for m in (True, False)}
        self.tree = {m: cKDTree(np.stack([self.x[i], self.z[i]], 1)) for m, i in self.idx.items()}

    def dem(self, x, z):
        """The real bare earth (LiDAR DEM, 2 m) under built points, in game heights; NaN off it."""
        import surface
        if self._dem is None:
            self._dem = surface.load("dem")
        tx, tz = self.frame.to_true(np.asarray(x, float), np.asarray(z, float))
        return surface.game_height(self._dem.at_xz(tx, tz))

    def near(self, x, z, rail, within):
        """For each point, the index of the nearest real sample of that mode (rail or road) within
        `within` real metres, or -1."""
        x, z = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(z, float))
        if self.tree is None:
            return np.full(len(x), -1)
        d, j = self.tree[rail].query(np.stack([x, z], 1), distance_upper_bound=within * self.scale)
        ok = np.isfinite(d)
        return np.where(ok, self.idx[rail][np.minimum(j, len(self.idx[rail]) - 1)], -1)

    def aligned(self, x, z, tx, tz, rail, within):
        """As near, but only a real sample running the same way (structure.nearest_aligned)."""
        import structure
        x, z = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(z, float))
        if self.tree is None:
            return np.full(len(x), -1)
        j = structure.nearest_aligned(self.tree[rail], np.stack([x, z], 1),
                                      np.stack([np.atleast_1d(tx), np.atleast_1d(tz)], 1).astype(float),
                                      self.tang[self.idx[rail]], within * self.scale)
        return np.where(j >= 0, self.idx[rail][np.maximum(j, 0)], -1)

    def aligned_other(self, x, z, tx, tz, rail, within, not_way):
        """The nearest real sample of the mode running the way (tx, tz) within `within` of the
        point (x, z), from a real way other than not_way, or -1."""
        import structure
        if self.tree is None:
            return -1
        t = structure.unit([[tx, tz]])[0]
        best, bd = -1, math.inf
        for q in self.tree[rail].query_ball_point([x, z], within * self.scale):
            j = self.idx[rail][q]
            if self.way[j] == not_way or abs(float(self.tang[j] @ t)) < structure.ALIGN:
                continue
            d = math.hypot(self.x[j] - x, self.z[j] - z)
            if d < bd:
                best, bd = j, d
        return best

    def aligned_pair(self, pa, ta, ra, ya, pb, tb, rb, yb, within):
        """The real samples two built points copy, from two different real ways: each the
        nearest running its piece's way within `within`. Where both pick the same way (at a
        shallow crossing or a merge both snap to one line), one of them is searched again
        among the other ways, keeping the choice whose real heights are nearer the built ones
        (ya, yb). (-1, -1) where there aren't two."""
        ja = self.aligned(pa[0], pa[1], ta[0], ta[1], ra, within)[0]
        jb = self.aligned(pb[0], pb[1], tb[0], tb[1], rb, within)[0]
        if ja < 0 and jb < 0:
            return -1, -1
        if ja >= 0 and jb >= 0 and self.way[ja] != self.way[jb]:
            return ja, jb
        choices = []
        if ja >= 0:
            choices.append((ja, self.aligned_other(pb[0], pb[1], tb[0], tb[1], rb, within, self.way[ja])))
        if jb >= 0:
            choices.append((self.aligned_other(pa[0], pa[1], ta[0], ta[1], ra, within, self.way[jb]), jb))
        choices = [(a, b) for a, b in choices if a >= 0 and b >= 0
                   and np.isfinite(self.surface[a]) and np.isfinite(self.surface[b])]
        if not choices:
            return -1, -1
        return min(choices, key=lambda c: abs(self.surface[c[0]] - ya) + abs(self.surface[c[1]] - yb))

    def height(self, x, z, rail, within, tx=None, tz=None):
        """The real surface under built points: the nearest real sample of the mode within
        `within` running the built line's way (tx, tz; any way when they are not given),
        otherwise the DEM. Also the class there ("" for the DEM). A deck passing under or over
        another real road would otherwise be judged against that road (Boulcott Street under
        The Terrace). Where a real bridge of another way passes within BRIDGE_NEAR and the
        height found is within BRIDGE_DY of that bridge's deck, the height is the bridge's, not
        the line's (the bare-earth DEM bridges over a short underpass, and structure.json's
        grade samples take it), so it is NaN: unknown."""
        x, z = np.atleast_1d(np.asarray(x, float)), np.atleast_1d(np.asarray(z, float))
        if self.tree is None:
            k = np.full(len(x), -1)
        elif tx is None:
            k = self.near(x, z, rail, within)
        else:
            k = self.aligned(x, z, tx, tz, rail, within)
        surf = np.where(k >= 0, self.surface[np.maximum(k, 0)] if self.tree is not None else np.nan, np.nan)
        cls = np.where(k >= 0, self.cls[np.maximum(k, 0)] if self.tree is not None else "", "").astype(object)
        miss = ~np.isfinite(surf)
        if miss.any():
            surf[miss] = self.dem(x[miss], z[miss])
            cls[miss] = ""
        if self.tree is not None:
            from scipy.spatial import cKDTree
            if not hasattr(self, "_bridges"):
                b = np.nonzero(self.cls == "bridge")[0]
                self._bridges = (b, cKDTree(np.stack([self.x[b], self.z[b]], 1)) if len(b) else None)
            b, btree = self._bridges
            if btree is not None:
                import structure
                own = np.where(k >= 0, self.way[np.maximum(k, 0)], -1)
                T = None if tx is None else structure.unit(np.stack(np.broadcast_arrays(
                    np.atleast_1d(np.asarray(tx, float)), np.atleast_1d(np.asarray(tz, float))), 1))
                if T is not None and len(T) == 1:
                    T = np.repeat(T, len(x), 0)
                for i, near_ in enumerate(btree.query_ball_point(np.stack([x, z], 1), BRIDGE_NEAR * self.scale)):
                    if not np.isfinite(surf[i]):
                        continue
                    for q in near_:
                        jb = b[q]
                        # a twin deck alongside runs the same way: only a crossing bridge counts
                        if T is not None and abs(float(self.tang[jb] @ T[i])) >= structure.ALIGN:
                            continue
                        if self.way[jb] != own[i] and abs(self.surface[jb] - surf[i]) <= BRIDGE_DY:
                            surf[i] = np.nan
                            break
        return surf, cls.astype(str)


# ---------------------------------------------------------------- the real road network (OSM)

GAP_REAL_NEAR = 5.0  # a built end or line this close (real metres) to an OSM way was built from it
GAP_LINK = 25.0      # an OSM way no longer than this (GAP_ENDS + 10 m) joining the two real ways is
                     # a real link the build left out: a torn join
_OSM = {}


class OsmNet:
    """The OSM roads (cache/osm/roads.json) on a map: each way's points in game coordinates and
    its vertices as (lat, lon) keys, so ways that share a vertex are joined."""
    def __init__(self, the_map):
        import json
        import os
        from scipy.spatial import cKDTree
        self.scale = the_map.scale
        path = os.path.join(_cn().game.ROOT, "cache", "osm", "roads.json")
        self.ok = os.path.exists(path)
        if not self.ok:
            return
        frame = the_map.frame(the_map.natural)
        els = [e for e in json.load(open(path, encoding="utf-8"))["elements"]
               if e["type"] == "way" and e.get("geometry")]
        self.keys, self.xz = [], []
        self.road = [bool(e.get("tags", {}).get("highway")) for e in els]   # not a railway
        self.at = defaultdict(set)
        own, pts = [], []
        for i, e in enumerate(els):
            k = [(g["lat"], g["lon"]) for g in e["geometry"]]
            xz = np.array([frame.xz(g) for g in e["geometry"]], float)
            self.keys.append(k); self.xz.append(xz)
            for q in k:
                self.at[q].add(i)
            own += [i] * len(xz); pts.append(xz)
        self.own = np.array(own)
        self.tree = cKDTree(np.concatenate(pts))

    def ways_near(self, x, z, within=GAP_REAL_NEAR):
        return {int(self.own[k]) for k in self.tree.query_ball_point([x, z], within * self.scale)}

    def length(self, i):
        return float(np.hypot(*np.diff(self.xz[i], axis=0).T).sum())

    def joined(self, wa, wb):
        """Whether some way of wa and some way of wb share a vertex, or a way no longer than
        GAP_LINK joins one to the other."""
        va = {q for i in wa for q in self.keys[i]}
        vb = {q for i in wb for q in self.keys[i]}
        if va & vb:
            return True
        for q in va:
            for i in self.at[q]:
                if i in wa or self.length(i) > GAP_LINK * self.scale:
                    continue
                if {self.keys[i][0], self.keys[i][-1]} & vb:
                    return True
        return False

    def real_end(self, x, z, ways):
        """Whether (x, z) is within GAP_REAL_NEAR of an end of one of these ways that no other
        way carries on from: a real dead end (or the end of the selection the build made)."""
        for i in ways:
            for e in (0, -1):
                if math.hypot(*(self.xz[i][e] - (x, z))) <= GAP_REAL_NEAR * self.scale and len(self.at[self.keys[i][e]]) == 1:
                    return True
        return False


MAP_HALF = 8640.0     # the map runs from -8640 to 8640 on both axes
EDGE_CUT = 40.0      # lines stop this far short of the edge (the user drags them on for outside connections)
EDGE_NEAR = 60.0     # a dead end within this of the edge is one of those ends: EDGE_CUT and some slack
DRIVE = {"motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
         "living_street", "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}


def at_edge(p, within=EDGE_NEAR):
    """Whether a point (x, y, z or x, z) lies within `within` of the map edge."""
    x, z = (p[0], p[2]) if len(p) > 2 else (p[0], p[1])
    return max(abs(x), abs(z)) >= MAP_HALF - within


class OsmReach:
    """Which OpenStreetMap roads open to cars are joined to each other inside the map: their
    lines, cut where they leave the map (EDGE_CUT in from the edge), every 4 real metres, each
    point labelled with its group. Two built pieces on roads of different groups meet only
    beyond the map edge, if at all."""
    STEP = 4.0

    def __init__(self, the_map):
        import json
        import os
        from scipy.spatial import cKDTree
        path = os.path.join(_cn().game.ROOT, "cache", "osm", "roads.json")
        self.ok = os.path.exists(path)
        self.tree = None
        if not self.ok:
            return
        frame = the_map.frame(the_map.natural)
        lim = MAP_HALF - EDGE_CUT
        parent = {}

        def find(a):
            parent.setdefault(a, a)
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a
        pts, keys = [], []
        for e in json.load(open(path, encoding="utf-8"))["elements"]:
            t = e.get("tags", {})
            if e["type"] != "way" or not e.get("geometry") or t.get("highway") not in DRIVE:
                continue
            if t.get("access") in ("no", "private") or t.get("motor_vehicle") in ("no", "private") \
                    or t.get("motorcar") in ("no", "private"):
                continue
            g = e["geometry"]
            xz = np.array([frame.xz(q) for q in g], float)
            k = [(q["lat"], q["lon"]) for q in g]
            inside = np.max(np.abs(xz), axis=1) <= lim
            for i in range(len(g) - 1):
                if not (inside[i] and inside[i + 1]):
                    continue
                parent[find(k[i])] = find(k[i + 1])
                n = max(1, int(np.hypot(*(xz[i + 1] - xz[i])) / (self.STEP * the_map.scale)))
                for f in np.arange(n + 1) / n:
                    pts.append(xz[i] + f * (xz[i + 1] - xz[i])); keys.append(k[i])
        self.label = [find(k) for k in keys]
        self.tree = cKDTree(np.array(pts)) if pts else None
        self.scale = the_map.scale

    def groups(self, P, within=6.0):
        """The groups of the roads within `within` real metres of points P (x, z)."""
        if not self.ok or self.tree is None or not len(P):
            return set()
        out = set()
        for near in self.tree.query_ball_point(np.asarray(P, float), within * self.scale):
            out |= {self.label[j] for j in near}
        return out


_REACH = {}


def osm_reach(the_map):
    if the_map.name not in _REACH:
        _REACH[the_map.name] = OsmReach(the_map)
    return _REACH[the_map.name]


def osm_net(the_map):
    if the_map.name not in _OSM:
        _OSM[the_map.name] = OsmNet(the_map)
    return _OSM[the_map.name]


def torn_join(osm, p, q, within):
    """Whether the real roads join beside a built dead end at p that stops short of a piece at q
    (both x, y, z): a real way the dead end copies, and the other piece doesn't, shares a
    vertex within `within` real metres of p with a real way the other piece copies, and the
    dead end is not a real one (OsmNet.real_end)."""
    wa = osm.ways_near(p[0], p[2])
    wb = osm.ways_near(q[0], q[2])
    own = wa - wb
    if not own or not wb or osm.real_end(p[0], p[2], wa):
        return False
    for i in own:
        near = np.hypot(osm.xz[i][:, 0] - p[0], osm.xz[i][:, 1] - p[2]) <= within * osm.scale
        if any(osm.at[osm.keys[i][k]] & wb for k in np.nonzero(near)[0]):
            return True
    return False


def osm_spacing(the_map, ref, pa, ta, pb, tb, within):
    """real_spacing for two streets structure.json doesn't have, from OpenStreetMap: the real
    road each built point (x, y, z) copies (the nearest way running its way, ta and tb, within
    `within` real metres, two different ways), as (the real spacing, from A's real point to B's
    way; the real height of A's over B's, the LiDAR ground on the two lines). None where either
    has none, or no ground."""
    lines = osm_lines(the_map)
    if lines is None:
        return None
    ja = lines.aligned(pa[0], pa[2], ta, within)
    jb = lines.aligned(pb[0], pb[2], tb, within, lines.way[ja]) if ja >= 0 else -1
    if ja < 0 or jb < 0:
        return None
    m = lines.way == lines.way[jb]
    gap = float(np.min(np.hypot(lines.x[m] - lines.x[ja], lines.z[m] - lines.z[ja])))
    h = ref.dem(np.array([lines.x[ja], lines.x[jb]]), np.array([lines.z[ja], lines.z[jb]]))
    if not np.all(np.isfinite(h)):
        return None
    return gap, float(h[0] - h[1])


def judge_gap(osm, p, q, s, t, ys, yt, d, ends=False):
    """Whether a gap counts: the dead end of piece s at p (height ys) stops d from piece t (at
    q, height yt, both x, y, z). It counts where the real roads join (a torn join), or where the
    dead end runs into t (within its half width and the game's collision ranges meet). It is
    listed where the dead end copies a real way end and t clears it, or (ends: q is t's dead
    end too) where both dead ends copy real way ends: a street closed part way along, as
    Howard Street and Douglas Street are (true scale, -3715,-3895 and -3484,-3568). Two ground
    pieces never clear each other by the collision ranges, so before 8 December 2026 two real
    dead ends facing each other always counted. Anything else counts."""
    cn = _cn()
    import corners
    hits = d < corners.half_width(t["prefab"]) and cn.collide(s["prefab"], ys, t["prefab"], yt)
    if hits or osm is None or not osm.ok:
        return True
    wa = osm.ways_near(p[0], p[2])
    wb = osm.ways_near(q[0], q[2])
    # the dead end's own ways are those near it that t doesn't copy: where t's way passes
    # within GAP_REAL_NEAR of the dead end (side gaps under 6 m) it belongs to t, and taking it
    # out of t's side instead could miss a real join
    own = wa - wb
    if own and wb and osm.joined(own, wb):
        return True
    clear = not cn.collide(s["prefab"], ys, t["prefab"], yt)
    both = ends and bool(wb) and osm.real_end(q[0], q[2], wb)
    return not (wa and osm.real_end(p[0], p[2], wa) and (clear or both))


# ---------------------------------------------------------------- side cuts

def real_lines(frame):
    """The real roads and railways from structure.json moved onto frame's map, as (tree of x, z;
    surface heights; whether each sample is rail; the REAL_NEAR reach in that map's metres), or
    None if the file isn't there or frame is None. Heights are not scaled."""
    import json
    import os
    from scipy.spatial import cKDTree
    path = os.path.join(_cn().game.ROOT, STRUCTURE)
    if frame is None or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        ways = json.load(fh)["ways"]
    xz = np.array([(x, z) for w in ways for x, z in zip(w["x"], w["z"])], float)
    x, z = frame.from_true(xz[:, 0], xz[:, 1])
    xz = np.stack([np.asarray(x, float), np.asarray(z, float)], 1)
    surf = np.array([y for w in ways for y in w["surface"]], float)
    rail = np.array([w["mode"] != "road" for w in ways for _ in w["x"]])
    return cKDTree(xz), surf, rail, REAL_NEAR * frame.scale


def osm_road_point(osm, x, z, within):
    """The nearest point on an OpenStreetMap road (not a railway) to (x, z), within `within`
    game metres, and the way's index, or (None, -1)."""
    if osm is None or not osm.ok:
        return None, -1
    best, bi, bd = None, -1, within
    for i in {int(osm.own[k]) for k in osm.tree.query_ball_point([x, z], within + 60.0 * osm.scale)}:
        if not osm.road[i]:
            continue
        P = osm.xz[i]
        if len(P) < 2:
            continue
        A, B = P[:-1], P[1:]
        D = B - A
        t = np.clip(((x - A[:, 0]) * D[:, 0] + (z - A[:, 1]) * D[:, 1]) / np.maximum((D ** 2).sum(1), 1e-9), 0, 1)
        C = A + t[:, None] * D
        d = np.hypot(C[:, 0] - x, C[:, 1] - z)
        j = int(np.argmin(d))
        if d[j] < bd:
            best, bi, bd = C[j], i, float(d[j])
    return best, bi


def dem_step(the_map, R, Off, osm=None):
    """The real step beside a street structure.json doesn't have: the LiDAR bare earth
    (RealRef.dem) at the same offset Off from the nearest OpenStreetMap road to R, less the bare
    earth on that road (the real road surface), and that road surface itself. (None, None) where
    there is no road within SIDE_DEM_NEAR or no DEM."""
    ref = real_ref(the_map)
    osm = osm if osm is not None else osm_net(the_map)
    c, _ = osm_road_point(osm, float(R[0]), float(R[1]), SIDE_DEM_NEAR * the_map.scale)
    if c is None:
        return None, None
    h = ref.dem(np.array([c[0], c[0] + Off[0]]), np.array([c[1], c[1] + Off[1]]))
    if not np.all(np.isfinite(h)):
        return None, None
    return float(h[1] - h[0]), float(h[0])


def side_cuts(net, samples, ground, real=None, the_map=None):
    from scipy.spatial import cKDTree
    cn = _cn()
    shaping = [s for s in net.segs if net.kind[s["id"]] in ("ground", "slope")]
    if not shaping:
        return []
    SP = np.concatenate([samples[s["id"]] for s in shaping])
    SH = np.concatenate([np.full(len(samples[s["id"]]), s["halfWidth"]) for s in shaping])
    pts, road, normal, owner = [], [], [], []
    for s in net.segs:
        if net.kind[s["id"]] != "ground":
            continue
        P = samples[s["id"]]
        if len(P) < 3:
            continue
        T = np.gradient(P[:, [0, 2]], axis=0)
        T /= np.maximum(np.hypot(T[:, 0], T[:, 1]), 1e-9)[:, None]
        Nrm = np.stack([-T[:, 1], T[:, 0]], 1)
        off = s["halfWidth"] + SIDE_OUT
        for sgn in (1, -1):
            pts.append(P[:, [0, 2]] + sgn * off * Nrm)
            road.append(P)
            normal.append(sgn * off * Nrm)
            owner += [s["id"]] * len(P)
    if not pts:
        return []
    Q = np.concatenate(pts); P = np.concatenate(road); Off = np.concatenate(normal); owner = np.array(owner)
    # land some piece's band reaches (this piece's own on the inside of a bend too), a tree
    # for each half width
    inside = np.zeros(len(Q), bool)
    for hw in np.unique(SH):
        d, _ = cKDTree(SP[SH == hw][:, [0, 2]]).query(Q, distance_upper_bound=hw + BAND)
        inside |= d - hw < BAND - 1.0
    G = ground(Q[:, 0], Q[:, 1])
    ok = ~inside & (G > SEA + 0.5)
    Q, R, Off, owner = Q[ok], P[ok][:, [0, 2]], Off[ok], owner[ok]
    St = G[ok] - P[ok][:, 1]
    P_y = P[ok][:, 1]
    Dg = ground(P[ok][:, 0], P[ok][:, 2]) - P[ok][:, 1]
    bad = np.abs(St) > SIDE_STEP
    if not bad.any():
        return []
    # stretches: flagged points on the same side within 1.5 sample steps of each other, through nodes
    idx = np.nonzero(bad)[0]
    bt = cKDTree(Q[idx])
    parent = np.arange(len(idx))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    for i, j in bt.query_pairs(cn.STEP * 1.6):
        if np.sign(St[idx[i]]) == np.sign(St[idx[j]]):
            parent[find(i)] = find(j)
    groups = defaultdict(list)
    for i in range(len(idx)):
        groups[find(i)].append(idx[i])
    out, matched = [], 0
    for g in groups.values():
        g = np.array(g)
        L = len(g) * cn.STEP
        if L < SIDE_LEN:
            continue
        k = g[np.argmax(np.abs(St[g]))]
        sids = sorted(set(owner[g].tolist()))
        p = {"type": "sidecut", "x": float(R[k, 0]), "z": float(R[k, 1]), "step": round(float(St[k]), 1),
             "dug": round(float(Dg[k]), 1), "length": round(L),
             "pieces": sorted({net.byid[i]["prefab"] for i in sids}), "segments": sids}
        if real is not None:
            # the same step from the real line nearby, at its real height: what the land
            # beside the real road or railway does
            tree, surf, rail, real_near = real
            is_rail = net.base[owner[k]] == "Train Track"
            # a street's own line: a real road further off than SIDE_DEM_NEAR is another
            # road (a main road the street meets), so the street is judged by the DEM below
            reach = real_near if is_rail else min(real_near, SIDE_DEM_NEAR * (the_map.scale if the_map else 1.0))
            near = [j for j in tree.query_ball_point(R[k], reach) if rail[j] == is_rail]
            if near:
                j = min(near, key=lambda j: float(np.hypot(*(tree.data[j] - R[k]))))
                q = tree.data[j] + Off[k]
                p["real"] = round(float(ground(np.array([q[0]]), np.array([q[1]]))[0] - surf[j]), 1)
        if "real" not in p and the_map is not None:
            r, road = dem_step(the_map, R[k], Off[k])
            if r is not None:
                p["real"] = round(r, 1)
                p["real_road"] = round(float(P_y[k]) - road, 1)
        import os as _os
        if _os.environ.get("SIDECUT_DEBUG"):   # prints each side cut and its evidence
            print("SIDECUT", round(p["x"]), round(p["z"]), p["step"], p["dug"], p.get("real"), p.get("real_road"), p["length"], real_cut(p))
        if real_cut(p):
            matched += 1
            continue
        out.append(p)
    if matched:
        print(f"  side cuts that match a real cutting or bank (not counted): {matched}")
    return out


def real_cut(p):
    """A side cut the real road or railway has too: the land beside it steps the same way
    (cut or fill), and by no more than SIDE_MATCH less, so the game shows a real cutting or
    embankment. Only a step clearly worse than the real one, or the other way, is a fault."""
    r = p.get("real")
    return r is not None and r * p["step"] > 0 and abs(p["step"]) <= abs(r) + SIDE_MATCH
