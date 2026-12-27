"""The UK motorway conversion: SH1 and SH2 built with the UK Road Project Motorways Pack
(Steam Workshop 1718180429) instead of the Mass Transit highways. Off by default; make_networks.py
--uk-motorways turns it on and writes "<out> roads uk.xml" and "<out> railways uk.xml".

OpenStreetMap draws each motorway as two one-way carriageways, mostly 8 to 19 m apart. Built as
two one-way highway pieces, 16 to 26 m wide each, they overlap, and separate.py has to push them
apart. The pack has a two-way motorway in one piece, 24, 30 or 36 m wide, with a grass median
and barriers, which keeps left whichever way it is laid (tested in the game on 5 December 2026).
So where the two carriageways run side by side closer than GAP, for at least MIN_PAIR metres,
they become one two-way piece along their middle, and where they split they stay one-way.

The merging is pairs.merge_close, the same as for divided city roads, with the motorway rules
below. A carriageway leaves the two-way piece in a Y at one node, over TAPER metres, the
carriageway coming in on the left of the traffic it joins (keeping left). A merged stretch stops
SPLIT_GAP short of any place where a ramp or a one-way road meets one carriageway part way
along, and of the stretch where that road runs beside the carriageway, so the ramp meets a
one-way carriageway piece as it does in the default build. A ramp never meets the two-way piece
itself: at a node the game's pathfinder lets cars into every other segment there (PathFind
checks the turn angle only for trains and trams), so a ramp on the two-way piece's middle line
would let cars cross the median. At a Y the same rule lets a car coming in on one carriageway
turn back out along the other, a U-turn there is no way to forbid without a mod; the pathfinder
takes it only when it is shorter than driving on to the next interchange.

After the merge each one-way motorway piece takes the pack's piece of its lanes:
- a ramp (OpenStreetMap *_link) becomes a slip road: 1, 2 or 3 lanes (12, 14 and 17 m wide);
- a carriageway left on its own becomes the slip road of its lanes too, the pack's only one-way
  piece, but stays a mainline for separate.py and fillet.py. A four-lane carriageway stays the
  Mass Transit Four Lane Highway, since the pack has no four-lane one-way piece.
The Terrace Tunnel's asymmetric highway, the Large Road through signalised junctions and the
city roads are left as they are.

The slip road follows the same Invert rule as the game's highways (from start node to end node
with Invert), so netbuild writes it like any one-way piece.

The piece names are the game's own. The slip roads are in the game's prefabs dump
(shots/netinfo.json); the two-way pieces are read from the pack's own asset files in the Workshop
folder (D:/SteamLibrary/steamapps/workshop/content/255710/1718180429, on 6 December 2026), which
name "UKR-MW 4L2W-24 L", "UKR-MW 6L2W-30" and "UKR-MW 8L2W-36", each with "_Data", " E", " B",
" S" and " T". The ground piece ends in "_Data", and its elevated, bridge, slope and tunnel
versions in " E", " B", " S" and " T". The four-lane motorway comes lit ("L") and not lit
("NL"); this uses the lit one. The six- and eight-lane ones have no L or NL in their names.
"""
import math

import numpy as np

import pairs

PACK = "1718180429.UKR-MW "

# internal kind -> the pack's piece without its version, its half width in the game, and how
# many lanes it has each way (0 for a one-way piece, whose lanes are in ONE_WAY_LANES)
TWO_WAY = {
    "UK Motorway 24": ("4L2W-24 L", 12.0, 2),
    "UK Motorway 30": ("6L2W-30", 15.0, 3),
    "UK Motorway 36": ("8L2W-36", 18.0, 4),
}
SLIP = {1: ("1L1W-9 Slip Road", 6.0), 2: ("2L1W-12 Slip Road", 7.0), 3: ("3L1W-15 Slip Road", 8.5)}
# one-way kinds: a carriageway on its own (a mainline) and a ramp, by lanes
CARRIAGEWAY = {n: f"UK Carriageway {n}" for n in SLIP}
SLIP_ROAD = {n: f"UK Slip Road {n}" for n in SLIP}
ONE_WAY = set(CARRIAGEWAY.values()) | set(SLIP_ROAD.values())
MAINLINE = set(TWO_WAY) | set(CARRIAGEWAY.values())


def piece(kind):
    """The pack's piece name, without its version, for an internal kind."""
    if kind in TWO_WAY:
        return TWO_WAY[kind][0]
    n = int(kind.rsplit(" ", 1)[1])
    return SLIP[n][0]


def half_width(kind):
    if kind in TWO_WAY:
        return TWO_WAY[kind][1]
    return SLIP[int(kind.rsplit(" ", 1)[1])][1]


def family(kind, grade, colour):
    """The kind's entry for make_networks.ROAD_KINDS: its ground, elevated, tunnel and slope
    pieces."""
    p = PACK + piece(kind)
    return dict(ground=p + "_Data", elevated=p + " E", tunnel=p + " T", slope=p + " S", grade=grade, colour=colour)


# -------------------------------------------------------------------------- the merge rules
# The one-way Mass Transit pieces make_networks.py gives a motorway carriageway, by lanes
HIGHWAY_LANES = {"Two Lane Highway": 2, "Highway": 3, "Four Lane Highway": 4}
GAP = 22.0        # carriageways closer than this, centre to centre, become one two-way piece
KEEP = 30.0       # a pair holds together across a widening up to this far apart ...
GAP_FILL = 120.0  # ... at most this long
MIN_PAIR = 150.0  # shortest side-by-side stretch worth merging: shorter ones would be a Y at
                  # each end with next to nothing between
MIN_WHOLE = 60.0  # shortest pair merged when it is the whole of both carriageways
NAMED_PAIR = 150.0  # carriageways with different names pair only over at least this length
END_GAP = 30.0    # a merged stretch stops this far short of where a carriageway meets another
                  # motorway, the Terrace Tunnel's piece or a bridge or tunnel end
SNAP_END = 20.0   # a merged stretch this close to an end where only city streets meet, or the
                  # map edge, runs on into it
TAPER = 60.0      # each carriageway leaves the two-way piece over this distance
SPLIT_GAP = 30.0  # ... and this far short of where a ramp or one-way road meets one carriageway,
SPLIT_REACH = 25.0  # or of any point of it while it runs closer than this beside the carriageway
U_TURN = 15.0     # a ramp that leaves the two-way piece and comes back to it within this is a
                  # U-turn between the old carriageways, and goes


def _cand(w):
    """A motorway carriageway: a one-way highway piece that is not a ramp."""
    return w["kind"] in HIGHWAY_LANES and not w.get("link")


def _match(a, b):
    """Whether carriageways with OpenStreetMap identities a and b (name, refs, class) can be
    the same motorway. The state highway number decides where both carriageways have one:
    the Urban Motorway's name is on SH1 and on SH2's carriageways at Ngauranga."""
    if a[2].endswith("_link") != b[2].endswith("_link"):
        return None
    if a[1] and b[1]:
        return "same" if a[1] & b[1] else None
    if a[0] and b[0]:
        return "same" if a[0] == b[0] else "named"
    return "maybe"


def _split(w):
    """A road that ends a merged stretch where it meets one carriageway in the middle: a ramp, a
    motorway carriageway or a one-way road. On the two-way piece it would meet both directions
    at one node."""
    return bool(w.get("link")) or w["kind"] == "HighwayRamp" or w["kind"] in HIGHWAY_LANES or w["kind"] in pairs.ONEWAY


def two_way_kind(lanes):
    """The two-way piece for two carriageways with this many lanes between them, rounding up so
    that neither direction loses a lane: 2+1 and 2+2 make the four-lane motorway, 3+2 and 3+3
    the six-lane one."""
    per = max(2, min(4, (lanes + 1) // 2))
    return next(k for k, v in TWO_WAY.items() if v[2] == per)


RULES = pairs.Rules(
    cand=_cand, open=pairs.CITY, two_way=set(TWO_WAY),
    gap=GAP, keep=KEEP, gap_fill=GAP_FILL, min_pair=MIN_PAIR, min_whole=MIN_WHOLE,
    named_pair=NAMED_PAIR, end_gap=END_GAP, snap_end=SNAP_END, taper=TAPER,
    split=_split, split_gap=SPLIT_GAP, split_reach=SPLIT_REACH, match=_match, lanes_of=lambda w: HIGHWAY_LANES.get(w["kind"], 1), two_way_kind=two_way_kind,
    label="UK motorways")


def _tidy(ways):
    """Tidy two things the merging leaves that only matter with a two-way piece:
    - a ramp whose two ends both lie on the two-way piece, a few metres apart (a U-turn that
      joined the two carriageways), makes a loop, and goes;
    - two short runs of carriageway, one each way between the same two points (where a merged
      stretch stops short of a junction the city stage had already merged), become one two-way
      piece along their middle."""
    key = pairs.key
    on_two = {key(p) for w in ways if w["kind"] in TWO_WAY for p in w["pts"]}
    drop = set()
    for i, w in enumerate(ways):
        P = w["pts"]
        if ((w.get("link") or w["kind"] == "HighwayRamp") and len(P) >= 2
                and key(P[0]) in on_two and key(P[-1]) in on_two
                and math.hypot(P[0][0] - P[-1][0], P[0][1] - P[-1][1]) < U_TURN):
            drop.add(i)
    touch = {}
    for i, w in enumerate(ways):
        if i not in drop:
            for p in {key(p) for p in w["pts"]}:
                touch[p] = touch.get(p, 0) + 1
    # runs of carriageway joined end to end where nothing else meets them, at their ends or
    # part way along
    cand = [i for i, w in enumerate(ways) if i not in drop and _cand(w) and not w.get("rbt")
            and len(w["pts"]) >= 2 and all(touch[key(p)] == 1 for p in w["pts"][1:-1])]
    starts = {}
    for i in cand:
        starts.setdefault(key(ways[i]["pts"][0]), []).append(i)
    runs, seen = [], set()
    for i in cand:
        if i in seen or (touch[key(ways[i]["pts"][0])] == 2
                         and any(key(ways[j]["pts"][-1]) == key(ways[i]["pts"][0]) for j in cand)):
            continue
        run = [i]
        seen.add(i)
        while True:
            e = key(ways[run[-1]]["pts"][-1])
            nxt = [j for j in starts.get(e, []) if j not in seen]
            if touch[e] != 2 or len(nxt) != 1:
                break
            run.append(nxt[0])
            seen.add(nxt[0])
        runs.append(run)
    pts_of = lambda run: [p for n, i in enumerate(run) for p in (ways[i]["pts"] if n == 0 else ways[i]["pts"][1:])]
    ends = {}
    for r in runs:
        P = pts_of(r)
        ends.setdefault((key(P[0]), key(P[-1])), []).append(r)
    made = []
    for (a, b), rs in ends.items():
        back = ends.get((b, a))
        if a >= b or not back or a == b:
            continue
        r1, r2 = rs[0], back[0]
        if any(i in drop for i in r1 + r2):
            continue
        P1, P2 = pts_of(r1), pts_of(r2)
        L1 = float(pairs._arclen(np.array(P1, float))[-1])
        L2 = float(pairs._arclen(np.array(P2, float))[-1])
        if max(L1, L2) > MIN_PAIR:
            continue
        w1, w2 = ways[r1[0]], ways[r2[0]]
        lanes = HIGHWAY_LANES[w1["kind"]] + HIGHWAY_LANES[w2["kind"]]
        # the middle of the two runs, point by point at the same share of each run's length,
        # so a curved pair stays curved
        A, B = np.array(P1, float), np.array(P2[::-1], float)
        sa, sb = pairs._arclen(A), pairs._arclen(B)
        u = np.linspace(0.0, 1.0, max(2, int(math.ceil(max(L1, L2) / 10.0)) + 1))
        mid = [((np.interp(t * sa[-1], sa, A[:, 0]) + np.interp(t * sb[-1], sb, B[:, 0])) / 2,
                (np.interp(t * sa[-1], sa, A[:, 1]) + np.interp(t * sb[-1], sb, B[:, 1])) / 2) for t in u]
        mid[0], mid[-1] = P1[0], P1[-1]
        made.append(pairs._piece(w1, mid, kind=two_way_kind(lanes), rbt=False,
                                 bridge=any(ways[i]["bridge"] for i in r1 + r2),
                                 tunnel=all(ways[i]["tunnel"] for i in r1 + r2),
                                 clip_start=False, clip_end=False))
        drop |= set(r1) | set(r2)
    print(f"  UK motorway tidy: {sum(1 for i in drop if ways[i].get('link') or ways[i]['kind'] == 'HighwayRamp')} "
          f"U-turn ramp(s) dropped, {len(made)} short pair(s) of carriageway made two-way")
    return [w for i, w in enumerate(ways) if i not in drop] + made


def convert(ways):
    """The roads of make_networks.pick_lines with SH1 and SH2 on the UK pieces."""
    ways = _tidy(pairs.merge_close(ways, RULES))
    by = {}
    for w in ways:
        k = w["kind"]
        if k == "HighwayRamp":
            w["kind"] = SLIP_ROAD[1]
        elif k in HIGHWAY_LANES:
            n = HIGHWAY_LANES[k]
            if w.get("link"):
                w["kind"] = SLIP_ROAD[min(n, 3)]
            elif n <= 3:
                w["kind"] = CARRIAGEWAY[n]
        if w["kind"] != k or w["kind"] in TWO_WAY:
            L = float(pairs._arclen(np.array(w["pts"], float))[-1])
            by[w["kind"]] = by.get(w["kind"], 0.0) + L
    print("  UK motorway pieces: " + ", ".join(f"{k} {v / 1000:.1f} km" for k, v in sorted(by.items())))
    return ways
