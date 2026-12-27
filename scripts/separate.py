"""Make room for the game's pieces before heights are worked out.

OpenStreetMap draws each carriageway, ramp and railway as a centreline, and lines that run
side by side are often closer together than the game's pieces are wide. separate() moves
such lines sideways, apart from each other, easing them out from the junctions where they
meet. fix_crossings() finds places where two lines cross with no junction, and makes sure the
line that goes over has a bridge long enough to climb over the other.

OpenStreetMap splits a road into many short ways. Both steps join those back into one line
first, so a road moves as a whole and a bridge can run on past the point where one way ends
and the next begins. Only real junctions, where three or more ways meet, stay where they are.

Each way is a dict with kind, pts (list of (x, z) in game metres), bridge, tunnel,
clip_start and clip_end, as make_networks.py builds them.
"""
import math
import os

import numpy as np
from scipy import ndimage as nd
from scipy.spatial import cKDTree

import ukmotorway
import pointkey

HALF_WIDTH = {"Four Lane Highway": 13.0, "Highway": 11.0, "Asymmetric Highway": 10.4,
              "Two Lane Highway": 8.0, "HighwayRamp": 6.0, "Train Track": 5.0, "Basic Road": 8.0,
              "Medium Road": 16.0, "Large Road": 16.0, "Oneway Road": 8.0, "Large Oneway": 16.0,
              "Small 4 Lane Road": 8.0, "Small 3 Lane 1 Way Road": 8.0, "Small 4 Lane 1 Way Road": 8.0, "Twoway Bus Only Expressway": 8.0}
# how readily each kind moves when two are too close: ramps give way to motorways, and a
# railway all but stays on its track: ramps and streets move for it (at 0.4 the track by
# Thorndon Quay took a third of each move and, spread along its long line, stood 14 m off its
# track at (-4401, 1721)). Only a motorway carriageway, which doesn't move here, still moves it.
MOBILITY = {"Four Lane Highway": 0.0, "Highway": 0.0, "Asymmetric Highway": 0.0,
            "Two Lane Highway": 0.0, "HighwayRamp": 1.0, "Train Track": 0.2, "Basic Road": 0.8,
            "Medium Road": 0.7, "Large Road": 0.6, "Oneway Road": 0.8, "Large Oneway": 0.6,
            "Small 4 Lane Road": 0.8, "Small 3 Lane 1 Way Road": 0.8, "Small 4 Lane 1 Way Road": 0.8, "Twoway Bus Only Expressway": 0.8}
GAP = 1.5           # clear space wanted between the edges of two pieces
# The outer strip of a motorway piece, a ramp or a track is not carriageway: the game's
# m_pavementWidth (shots/netinfo.json) is 2 m of verge and barrier on each side of every motorway
# piece and ramp, and 1.9 m of ballast shoulder on the track. Two pieces that share no node don't
# clip each other at all (review/game_rules, 2.3), so two such lines may stand with those strips
# over each other, verge on verge, and the lanes and sealed shoulders still clear. Asked to keep
# their full widths and GAP apart, a ramp stood 18.5 m from a carriageway whose real slip lane is
# 7 to 10 m away, opposing carriageways 17.5 m apart where the real ones are 9, and the track
# beside SH2 went out onto the seawall (survey cause 4, atlas cause B). netbuild ties the heights
# of motorway lines this close (side_ties), so the two verges lie in one plane. Streets keep
# their full width: their outer strip is a footpath.
SHOULDER = {"Four Lane Highway": 2.0, "Highway": 2.0, "Asymmetric Highway": 1.4, "Two Lane Highway": 2.0,
            "HighwayRamp": 2.0, "Train Track": 1.5}
SHOULDER_GAP = 0.5  # and that pair is kept this far clear of pavement touching pavement
TAPER = 90.0        # distance from a junction over which lines that meet there ease apart
MERGE_RELAX = 90.0  # and beyond it, the distance over which they come back to verge on verge
STEP = 5.0          # sample spacing
SMOOTH = 40.0       # a sideways move is spread along the line over about this many metres
EASE_IN = 50.0      # and then smoothed over about this many
MAX_SHIFT = 25.0    # no line moves further sideways than this
ASK_EASE = 0.25     # a point eased to less than this share of a move asks for none (see separate)
LIMIT_RUN = 1.5     # a limit on a move holds over this many times SMOOTH (LONG_SMOOTH) along the line
ASK_MOST = 2.5      # and no point asks for more than this many times the move it needs itself
# Motorway mainlines and railways are long, gently curving lines: a sideways move along them is
# spread over LONG_SMOOTH and eased over LONG_EASE, so they shift as a whole rather than bulge
# out and back between every ramp (the "wiggly motorways" of 5 December). They also give way
# least: ramps and streets move for them.
MAINLINE = {"Four Lane Highway", "Highway", "Asymmetric Highway", "Two Lane Highway"}
# the UK motorway pieces (make_networks.py --uk-motorways): the two-way motorway and a
# carriageway on its own are mainlines, the slip roads are ramps
WIDEST_BASE = max(HALF_WIDTH.values())   # the widest of the pieces above, for the search radius
for _k in ukmotorway.MAINLINE | ukmotorway.ONE_WAY:
    HALF_WIDTH[_k] = ukmotorway.half_width(_k)
    MOBILITY[_k] = 0.0 if _k in ukmotorway.MAINLINE else 1.0
MAINLINE |= ukmotorway.MAINLINE
LONG_SMOOTH = 150.0
LONG_EASE = 150.0
# The two opposing carriageways of one motorway may sit this share of their full widths apart,
# so their shoulders overlap a little rather than the carriageways bending apart.
OPPOSED = 1.0
WIDEN_GAP = 1.5     # and this far apart besides, as GAP between other lines
FORK_FULL = 180.0   # the two lines of a fork keep their full widths apart this far past its arms (_widen)
WIDEN_REACH = 40.0 # opposing carriageways further apart than this are separate roads
WIDEN_SPREAD = 300.0  # a widening is held over this stretch...
WIDEN_EASE = 150.0    # ...and eased in and out over about this much
MAIN_TAPER = 100.0    # a mainline pinned at a motorway junction eases its widening to nothing over this
MAIN_TURN = 30.0    # a mainline runs on through a ramp junction if it turns less than this there
FOLLOW = 80.0       # a ramp eases across to a moved mainline junction over this distance
PARALLEL = 0.6      # lines push each other only when their directions are within ~53 degrees
SIDE_MIN = 1.0      # lines that started at least this far apart sideways keep their sides
BRIDGE_REACH = 170.0  # a bridge added at a crossing runs this far either side of it
LONG_TUNNEL = 300.0   # a tunnel this long is deep enough to pass under anything
RING_REACH = 140.0    # a road leaving a raised roundabout is a bridge this far, enough to come
                      # down a bridge's clearance at netbuild's BRIDGE_GRADE

key = pointkey.key


def wanted(hw_a, sh_a, hw_b, sh_b):
    """How far apart the centres of two lines must be: their half widths and GAP, or where both
    have a verge (SHOULDER) their half widths less both verges, plus SHOULDER_GAP. Works on
    arrays."""
    both = (np.asarray(sh_a) > 0) & (np.asarray(sh_b) > 0)
    return np.where(both, hw_a + hw_b - sh_a - sh_b + SHOULDER_GAP, hw_a + hw_b + GAP)


def _is_main(w):
    """Whether a way is a motorway mainline. A motorway link of two or three lanes is built as a
    Two Lane Highway or Highway (make_networks.piece_for picks by lanes), but it is still a ramp:
    it moves out of the mainline's way and is not held as one. Taken as a mainline, the Johnsonville
    on-ramp, the collector lane beside SH1 southbound above Ngauranga, and links at Ngauranga, Dowse,
    Petone and the Terrace lay on the motorway beside them, since neither line would move."""
    return w["kind"] in MAINLINE and not w.get("link")


def _crosses(p, q, a, b):
    """Whether segment pq crosses segment ab (not just touches it)."""
    d = lambda u, v, w: (v[0] - u[0]) * (w[1] - u[1]) - (v[1] - u[1]) * (w[0] - u[0])
    return d(p, q, a) * d(p, q, b) < 0 and d(a, b, p) * d(a, b, q) < 0


def _overbridges(ways):
    """Motorway links built as motorway pieces whose bridge crosses a motorway mainline. Such a
    link stays put like a mainline: it crosses where it really does, and moved along the motorway,
    the Dowse link's overbridge pulled its foot 20 m along the carriageway it leaves. Links that
    run on a viaduct beside the motorway (the Terrace's) still move like ramps."""
    segs = [(a, b) for w in ways if _is_main(w) for a, b in zip(w["pts"][:-1], w["pts"][1:])]
    if not segs:
        return set()
    S = np.array([[a[0], a[1], b[0], b[1]] for a, b in segs])
    lo, hi = np.minimum(S[:, :2], S[:, 2:]), np.maximum(S[:, :2], S[:, 2:])
    out = set()
    for i, w in enumerate(ways):
        if not (w.get("link") and w["bridge"] and w["kind"] in MAINLINE):
            continue
        for p, q in zip(w["pts"][:-1], w["pts"][1:]):
            near = np.nonzero((lo[:, 0] <= max(p[0], q[0])) & (hi[:, 0] >= min(p[0], q[0]))
                              & (lo[:, 1] <= max(p[1], q[1])) & (hi[:, 1] >= min(p[1], q[1])))[0]
            if any(_crosses(p, q, *segs[n]) for n in near):
                out.add(i)
                break
    return out


def _length(pts):
    return sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts[:-1], pts[1:]))


def _topology(ways):
    """How many ways touch each point, and which points are joins: where exactly two ways
    meet end to end and nothing else."""
    touch, ends = {}, {}
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            touch.setdefault(key(p), set()).add(i)
            if k == 0 or k == len(w["pts"]) - 1:
                ends.setdefault(key(p), []).append((i, k == 0))
    joins = {k for k, e in ends.items() if len(e) == 2 and len(touch[k]) == 2 and e[0][0] != e[1][0]}
    return touch, ends, joins


def _main_joins(ways, ends):
    """Points where exactly two motorway mainline ways meet end to end, carrying on within
    MAIN_TURN degrees, and anything else there (ramps) only joins them. A mainline runs on
    through such a point as one line, and moves through it as one."""
    out = set()
    for k, e in ends.items():
        m = [(i, st) for i, st in e if _is_main(ways[i])]
        if len(m) != 2 or m[0][0] == m[1][0]:
            continue
        if any(_is_main(ways[i]) for i, _ in e if (i, _) not in m):
            continue
        dirs = []
        for i, st in m:
            P = ways[i]["pts"]
            a, b = (P[0], P[1]) if st else (P[-1], P[-2])
            L = math.hypot(b[0] - a[0], b[1] - a[1]) or 1.0
            dirs.append(((b[0] - a[0]) / L, (b[1] - a[1]) / L))
        # leaving the point, the two must head in nearly opposite directions
        if dirs[0][0] * dirs[1][0] + dirs[0][1] * dirs[1][1] < -math.cos(math.radians(MAIN_TURN)):
            out.add(k)
    return out


def _chains(ways):
    """Ways joined end to end through joins, and motorway mainlines also through the junctions
    where only ramps join them. Each chain is a list of (way index, reversed)."""
    touch, ends, joins = _topology(ways)
    mjoins = _main_joins(ways, ends)
    # A mainline and a ramp (or street) that meet end to end with nothing else there are not
    # one line. Chained together, the ramp took the mainline's width and its refusal to move,
    # so it could never be pushed off the carriageway beside it: 14 overlaps on 5 December,
    # among them the gores at the Terrace Tunnel and Dowse. The point is a junction instead.
    # A motorway link built as a motorway piece and a one-lane ramp that meet end to end are not
    # one line either, though both now move as ramps: chained, the Dowse link's overbridge and the
    # ramp up from Hutt Road moved as one, 19 m, and the ramp went 14 m up the hillside into a cut.
    joins = {k for k in joins
             if len({(_is_main(ways[i]), ways[i]["kind"] in MAINLINE) for i, _ in ends[k]}) == 1}
    used, chains = set(), []
    for i in range(len(ways)):
        if i in used:
            continue
        used.add(i)
        chain = [(i, False)]
        for forward in (True, False):
            while True:
                j, rev = chain[-1] if forward else chain[0]
                pts = ways[j]["pts"]
                # the free end of the chain in the direction we are growing
                tip = key(pts[-1] if (forward != rev) else pts[0])
                if tip in joins:
                    nxt = [(k, at_start) for k, at_start in ends[tip] if k != j]
                elif tip in mjoins and _is_main(ways[j]):
                    nxt = [(k, at_start) for k, at_start in ends[tip] if k != j and _is_main(ways[k])]
                else:
                    break
                if not nxt or nxt[0][0] in used:
                    break
                k, at_start = nxt[0]
                used.add(k)
                if forward:
                    chain.append((k, not at_start))
                else:
                    chain.insert(0, (k, at_start))
        chains.append(chain)
    return chains, touch, joins, mjoins


def _ease(x, taper):
    t = np.clip(x / taper, 0, 1)
    return t * t * (3 - 2 * t)


CLIP_FORK = 6.0     # two mainlines cut off at the map edge this close together are the arms of a fork beyond it
SQUEEZED = 0.6      # a pair of mainlines the spread leaves closer than this share of the gap it had, or of the
                    # gap it needs if that is less, has been pushed together (_widen)


def _widen(lines, offs):
    """Spread the two opposing carriageways of each motorway (and motorways running side by
    side) apart until the game's pieces fit. Each line moves away from its neighbour by half of
    what is missing,
    held over WIDEN_SPREAD and eased over WIDEN_EASE, so a motorway widens and narrows
    smoothly instead of bulging between ramps, and the two can't cross.

    A line moves away from its nearest neighbour only, so one with a line on each side can be
    pushed into the other: on the 1.5x map SH2's two carriageways at Ngauranga, 18 m apart, were
    each pushed 11 m towards the other (one off the fork it starts at, one off the flyover that
    leaves the map edge 2 m from it) and came out on one line, joined at a node and stacked on a
    bridge. So two lines cut off at the map edge within CLIP_FORK of each other are taken as the
    arms of a fork beyond the edge and don't push each other within FORK_FULL of it. And where
    the spread leaves two lines that keep to their own sides (not a flyover crossing the line it
    leaves) closer than SQUEEZED of the gap they had, or of the gap they need if that is less,
    both lines' moves are scaled back there, eased along each line, until the pair has that gap
    again. Pairs only a little closer are left: the true-scale map has several within 3 m of
    what they need, and is built as it was."""
    mains = [i for i, l in enumerate(lines) if l["wide"] and l["hw"] > 0]
    mains = [i for i in mains if not all(l_ < 0 for l_ in lines[i]["level"])]
    if len(mains) < 2:
        return
    P = np.concatenate([lines[i]["P0"] for i in mains])
    T = np.concatenate([lines[i]["tang"] for i in mains])
    own = np.concatenate([np.full(len(lines[i]["P0"]), i) for i in mains])
    idx_in = np.concatenate([np.arange(len(lines[i]["P0"])) for i in mains])
    hw = np.concatenate([lines[i]["hws"] for i in mains])
    fork = np.concatenate([lines[i]["fork"] for i in mains])
    sh = np.concatenate([lines[i]["shs"] for i in mains])
    em = np.concatenate([lines[i]["ease_main"] for i in mains])
    tree = cKDTree(P)
    # Past the end of a fork's arms (forks.py) the two lines are spread like any other pair, and
    # the spread reaches back along the arms. forks.py leaves the arms' ends 20 m apart so they
    # part at 18 degrees; verge on verge beyond them, the ends of the SH2 arms at (-555, 2466)
    # were drawn back to 9 m apart and the arms lay on each other for 60 m. Within FORK_FULL of
    # the arms the two lines of a fork keep their full widths and GAP, as two lines that meet do.
    forks_of = {i: set(int(f) for f in lines[i]["fork"] if f) for i in mains}
    fork_at = {i: np.nonzero(lines[i]["fork"])[0] for i in mains}
    # lines cut off at the map edge together: (line, other line) -> which of the line's ends
    efork = {}
    ends = [(i, at_end, lines[i]["P0"][-1 if at_end else 0])
            for i in mains for at_end, on in enumerate(lines[i]["clip"]) if on]
    for a in range(len(ends)):
        for b in range(a + 1, len(ends)):
            (i, ei, p), (j, ej, q) = ends[a], ends[b]
            if i != j and float(np.hypot(*(p - q))) <= CLIP_FORK:
                efork.setdefault((i, j), []).append(ei)
                efork.setdefault((j, i), []).append(ej)

    def apart(i, k, j):
        """Whether sample k of line i and sample j (of all the mainlines' samples) are two lines
        side by side that should stand clear of each other."""
        l = lines[i]
        # opposing carriageways, or two motorways running side by side the same way
        if own[j] == i or abs(float(np.dot(l["tang"][k], T[j]))) < 0.8:
            return False
        if l["fork"][k] and l["fork"][k] == fork[j]:
            return False                    # the other arm of its own fork (forks.py)
        for at_end in efork.get((i, int(own[j])), ()):
            if (l["arc"][-1] - l["arc"][k] if at_end else l["arc"][k]) <= FORK_FULL:
                return False                # the other arm of a fork beyond the map edge
        return True
    near = {}
    for i in mains:
        l = lines[i]
        n_ = len(l["P0"])
        shift = np.zeros(n_)
        near[i] = tree.query_ball_point(l["P0"], WIDEN_REACH)
        for k, idx in enumerate(near[i]):
            best = None
            for j in idx:
                if not apart(i, k, j):
                    continue
                d = float(np.hypot(*(l["P0"][k] - P[j])))
                if best is None or d < best[0]:
                    best = (d, j)
            if best is None:
                continue
            d, j = best
            side = np.sign(float(np.dot(l["P0"][k] - P[j], l["normal"][k]))) or 1.0
            want = float(wanted(l["hws"][k], l["shs"][k], hw[j], sh[j]))
            if forks_of[i] & forks_of[int(own[j])] and np.abs(fork_at[i] - k).min() * STEP <= FORK_FULL:
                want = l["hws"][k] + hw[j] + GAP
            # each takes half, or more where the other is held by a junction near it and can't
            # take its half: the pair at (8450, 8346) stood 2.3 m short beside a held junction.
            # Where two opposing carriageways run into a junction they share (SH2 at (7172, 7435)
            # and (7319, 7529)), both are held there and each asks only for what it can take, so
            # the 300 m spread does not carry a 15 to 17.5 m ask out along the free road.
            e_i, e_j = float(l["ease_main"][k]), float(em[j])
            oj, kj = int(own[j]), int(idx_in[j])
            sh_ks = l["touches"] & lines[oj]["touches"]
            at_shared = (bool(sh_ks) and float(np.dot(l["tang"][k], T[j])) < 0
                         and any(abs(l["arc"][k] - a_) < MAIN_TAPER and abs(lines[oj]["arc"][kj] - b_) < MAIN_TAPER
                                 for sk in sh_ks for a_ in l["jpos"][sk] for b_ in lines[oj]["jpos"][sk]))
            if at_shared and e_i + e_j < 1.0:
                shift[k] = side * max(0.0, (want - d) * e_i)
            else:
                shift[k] = side * max(0.0, (want - d) / max(1.0, e_i + e_j))
        if not shift.any():
            continue
        w = int(WIDEN_SPREAD / STEP)
        grow = nd.maximum_filter1d(np.abs(shift), w | 1) * np.sign(nd.gaussian_filter1d(shift, w / 2))
        o = nd.gaussian_filter1d(grow, WIDEN_EASE / STEP, mode="nearest")
        offs[i] = np.clip(o, -MAX_SHIFT, MAX_SHIFT) * l["ease_main"]
    # two lines that cross have no side to keep: they are left to the rest of separate()
    sides = {}
    for i in mains:
        l = lines[i]
        for k, idx in enumerate(near[i]):
            for j in idx:
                if apart(i, k, j):
                    across = float(np.dot(l["P0"][k] - P[j], l["normal"][k]))
                    if abs(across) > 1.0:
                        sides.setdefault((i, int(own[j])), set()).add(across > 0)
    crossing = {pair for pair, sg in sides.items() if len(sg) == 2}
    crossing |= {(j, i) for i, j in crossing}
    first = {i: int(f) for i, f in zip(mains, np.cumsum([0] + [len(lines[i]["P0"]) for i in mains]))}
    held = None
    for _ in range(6):
        Pn = np.concatenate([lines[i]["P0"] + offs[i][:, None] * lines[i]["normal"] for i in mains])
        scale = {i: np.ones(len(lines[i]["P0"])) for i in mains}
        worst = None
        for i in mains:
            l = lines[i]
            for k, idx in enumerate(near[i]):
                for j in idx:
                    oj, kj = int(own[j]), int(idx_in[j])
                    if (offs[i][k] == 0.0 and offs[oj][kj] == 0.0) or (i, oj) in crossing or not apart(i, k, j):
                        continue
                    d_old = float(np.hypot(*(l["P0"][k] - P[j])))
                    d_new = float(np.hypot(*(Pn[first[i] + k] - Pn[j])))
                    least = min(d_old, float(wanted(l["hws"][k], l["shs"][k], hw[j], sh[j])))
                    if d_new < SQUEEZED * least and d_new < d_old:
                        t = max(0.0, (d_old - least) / max(d_old - d_new, 1e-6))
                        scale[i][k] = min(scale[i][k], t)
                        scale[oj][kj] = min(scale[oj][kj], t)
                        if worst is None or least - d_new > worst[0]:
                            worst = (least - d_new, float(l["P0"][k][0]), float(l["P0"][k][1]), d_old, d_new)
        if worst is None:
            break
        held = held or worst
        w = int(WIDEN_EASE / STEP)
        for i in mains:
            if (scale[i] < 1.0).any():
                sc = nd.gaussian_filter1d(nd.minimum_filter1d(scale[i], (w // 2) | 1, mode="nearest"),
                                          w / 4, mode="nearest")
                offs[i] = offs[i] * np.minimum(scale[i], sc)
    print(f"  spread motorway carriageways apart, at most {max(float(np.abs(offs[i]).max()) for i in mains):.0f} m each")
    if held:
        print(f"  and held them back where a line pushed off one neighbour would have run into another: the worst at "
              f"({held[1]:.0f},{held[2]:.0f}), two lines {held[3]:.1f} m apart left {held[4]:.1f} m apart")


CROWD_HOLD = 40.0   # a junction this near, along one of its own lines, to where that line meets the
                    # mainline beside it is part of that join and is left where it is


def _crowded(ways, lines, offs, real):
    """Junctions of ramps and streets that sit inside the width of a motorway mainline they don't
    belong to, and how far each must move to clear it: {point: (dx, dz)}.

    separate() holds every place where three or more ways meet where OpenStreetMap drew it, and
    only eases the lines between. A junction drawn beside a carriageway, as most are where a ramp
    splits or two ramps merge by the motorway, stays inside the carriageway's piece, so the
    lines leaving it lie on the motorway for their first 60 to 80 m whatever the easing does: the
    collector lane beside SH1 southbound above Ngauranga (both ends), Johnsonville's ramps. Such
    a junction steps straight out from the mainline, as it stands after _widen (mainlines don't
    move after that), until the two pieces clear each other by GAP, and its lines follow it.
    Junctions on a mainline, on a roundabout or on a railway stay where they are, and so does a
    junction CROWD_HOLD or nearer, along one of its own lines, to where that line meets the
    mainline, since it is part of that join."""
    mains = [i for i, l in enumerate(lines) if l["main"]]
    if not mains:
        return {}
    MP = np.concatenate([lines[i]["P0"] + offs[i][:, None] * lines[i]["normal"] for i in mains])
    MT = np.concatenate([lines[i]["tang"] for i in mains])
    MN = np.concatenate([lines[i]["normal"] for i in mains])
    ML = np.concatenate([np.full(len(lines[i]["P0"]), i) for i in mains])
    MHW = np.concatenate([lines[i]["hws"] for i in mains])
    MSH = np.concatenate([lines[i]["shs"] for i in mains])
    MLEV = np.concatenate([lines[i]["level"] for i in mains])
    tree = cKDTree(MP)
    reach = max(l["hw"] for l in lines) + max(lines[i]["hw"] for i in mains) + GAP
    members, at_j = {}, {}               # the lines through each junction, and the ways that meet there
    for i, l in enumerate(lines):
        for n, vi in enumerate(l["vidx"]):
            kv = key(l["verts"][n])
            if kv in real:
                members.setdefault(kv, []).append((i, vi))
                at_j.setdefault(kv, set()).update(j for j, _, _ in l["owner"][n])
    out = {}
    for kv, mem in members.items():
        # only the ways that meet at this junction count: a long street that touches a roundabout
        # far away still steps out here
        if any(lines[i]["main"] for i, _ in mem) or any(
                ways[j]["kind"] == "Train Track" or ways[j].get("rbt") for j in at_j[kv]):
            continue
        p = np.array(kv, float)
        hw = max(max(lines[i]["hws"][max(vi - 1, 0):vi + 2]) for i, vi in mem)
        sh = min(min(lines[i]["shs"][max(vi - 1, 0):vi + 2]) for i, vi in mem)
        worst = None
        for n in tree.query_ball_point(p, reach):
            m = ML[n]
            want = float(wanted(hw, sh, MHW[n], MSH[n]))
            d = float(np.hypot(*(p - MP[n])))
            if d >= want:
                continue
            if not any(lines[i]["level"][vi] == MLEV[n] and abs(float(np.dot(lines[i]["tang"][vi], MT[n]))) >= PARALLEL
                       for i, vi in mem):
                continue
            if worst is None or want - d > worst[0]:
                worst = (want - d, n, d)
        if worst is None:
            continue
        deficit, n, d = worst
        m = ML[n]
        # part of a join with that mainline a few metres on
        near_join = False
        for i, vi in mem:
            a0 = lines[i]["arc"][vi]
            for k2 in lines[i]["touches"] & lines[m]["touches"]:
                if any(abs(a - a0) < CROWD_HOLD for a in lines[i]["jpos"].get(k2, ())):
                    near_join = True
        if near_join:
            continue
        # straight out from the nearest point, and on until clear of the whole carriageway (on a
        # bend another point of it may be nearer), but not into another mainline. A junction on
        # the mainline's centre line has no direction away from it: it goes out square to the
        # mainline, on the side its lines leave on
        if d >= 0.5:
            u = (p - MP[n]) / d
        else:
            nrm = MN[n]
            away = sum(lines[i]["P0"][min(vi + 4, len(lines[i]["P0"]) - 1)] + lines[i]["P0"][max(vi - 4, 0)] - 2 * p
                       for i, vi in mem)
            u = nrm * (1.0 if float(np.dot(away, nrm)) >= 0 else -1.0)
        q = p + u * deficit
        for _ in range(4):
            short = max([float(wanted(hw, sh, MHW[n2], MSH[n2])) - float(np.hypot(*(q - MP[n2])))
                         for n2 in tree.query_ball_point(q, reach)] or [0.0])
            if short <= 0.5:
                break
            q = q + u * short
        if short > 0.5 or float(np.hypot(*(q - p))) > MAX_SHIFT:
            continue
        out[kv] = (float(q[0] - p[0]), float(q[1] - p[1]))
    for l in lines:
        if l["main"]:
            continue
        arc = l["arc"]
        held = np.array(sorted({a for a_s in l["jpos"].values() for a in a_s}))
        for n, vi in enumerate(l["vidx"]):
            kv = key(l["verts"][n])
            if kv not in out:
                continue
            a0 = arc[vi]
            others = held[np.abs(held - a0) > 1e-6]
            ahead, behind = others[others > a0], others[others < a0]
            L_on = min(FOLLOW, float(ahead.min() - a0)) if len(ahead) else FOLLOW
            L_back = min(FOLLOW, float(a0 - behind.max())) if len(behind) else FOLLOW
            s_ = arc - a0
            t = np.clip(np.where(s_ >= 0, s_ / max(L_on, 1e-6), -s_ / max(L_back, 1e-6)), 0, 1)
            f = 1 - t * t * (3 - 2 * t)
            l["P0"] = l["P0"] + f[:, None] * np.array(out[kv])[None, :]
    if out:
        print(f"  {len(out)} junction(s) of ramps or streets stepped out of a motorway beside them, "
              f"at most {max(math.hypot(*v) for v in out.values()):.0f} m")
    return out


def separate(ways, iterations=60):
    chains, touch, joins, mjoins = _chains(ways)
    over = _overbridges(ways)
    junction = {k for k, s in touch.items() if len(s) >= 3}
    real = set(junction)                            # where three or more ways meet
    # Points a motorway mainline runs on through, where only ramps or streets meet it: the
    # motorway joins, and points inside one mainline way where a ramp ends. The mainline is not
    # held there, so it moves as one line, and the ramps follow it (see the end of this
    # function). Held at the second kind, a carriageway moved out 6 to 10 m, back to its
    # OpenStreetMap line at the ramp, and out again: the wiggle left on 5 December.
    mpass = set(mjoins)
    wends = {}
    for i, w in enumerate(ways):
        wends.setdefault(key(w["pts"][0]), set()).add(i)
        wends.setdefault(key(w["pts"][-1]), set()).add(i)
    for k, s_ in touch.items():
        m = [i for i in s_ if _is_main(ways[i])]
        if len(m) == 1 and m[0] not in wends.get(k, ()):
            mpass.add(k)
    for w in ways:                                  # ends of the network stay put too
        for p in (w["pts"][0], w["pts"][-1]):
            if key(p) not in joins:
                junction.add(key(p))

    # each chain as one line of samples, remembering where each way's points fall
    lines = []
    for chain in chains:
        verts, owner = [], []                       # owner: (way index, reversed, vertex index)
        for j, rev in chain:
            pts = ways[j]["pts"][::-1] if rev else ways[j]["pts"]
            for n, p in enumerate(pts):
                if verts and n == 0:
                    owner[-1] = owner[-1] + [(j, rev, n)]
                    continue
                verts.append(p); owner.append([(j, rev, n)])
        # the level of each stretch: tunnel -1, bridge 1, on the ground 0
        wlev = lambda j: -1 if ways[j]["tunnel"] else (1 if ways[j]["bridge"] else 0)
        main = all(_is_main(ways[j]) for j, _ in chain)
        pin = lambda q: key(q) in junction and not (main and key(q) in mpass)
        P, fixed, vidx = [verts[0]], [pin(verts[0])], [0]
        lev = [wlev(owner[0][-1][0])]
        # each sample's half width is its own way's: a mainline chain runs through Four Lane,
        # Highway and Two Lane stretches, and taken at its widest everywhere it pushed ramps and
        # streets beside its narrower stretches up to 5 m further than its pieces need
        whw = lambda j: HALF_WIDTH[ways[j]["kind"]]
        hws = [whw(owner[0][-1][0])]
        # the two arms of a fork laid out by forks.py carry its mark: they already leave each
        # other at the angle the game needs, so _widen doesn't spread them apart as well
        wfk = lambda j: ways[j].get("fork", 0)
        fks = [wfk(owner[0][-1][0])]
        wsh = lambda j: SHOULDER.get(ways[j]["kind"], 0.0)
        shs = [wsh(owner[0][-1][0])]
        for n, (a, b) in enumerate(zip(verts[:-1], verts[1:])):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            m = max(1, int(L // STEP))
            here = wlev(owner[n][-1][0])
            for k in range(1, m):
                t = k / m
                P.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))); fixed.append(False); lev.append(here)
                hws.append(whw(owner[n][-1][0])); fks.append(wfk(owner[n][-1][0])); shs.append(wsh(owner[n][-1][0]))
            P.append(b); fixed.append(pin(b)); vidx.append(len(P) - 1); lev.append(here)
            hws.append(whw(owner[n][-1][0])); fks.append(wfk(owner[n][-1][0])); shs.append(wsh(owner[n][-1][0]))
        P = np.array(P, float)
        arc = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        jarc = arc[np.nonzero(fixed)[0]]
        J = np.min(np.abs(arc[:, None] - jarc[None, :]), axis=1) if len(jarc) else np.full(len(P), 1e9)
        # distance to the nearest place where three or more ways meet and hold this line still,
        # leaving out the line's own ends at a dead end or the map edge. A mainline's motorway
        # joins don't hold it, so they don't count: counted, a ramp's wanted gap from its
        # mainline shrank near every other ramp junction on it (Pito-One's 80 degree kink).
        rarc = np.array([arc[vi] for n, vi in enumerate(vidx) if key(verts[n]) in real and fixed[vi]])
        JR = np.min(np.abs(arc[:, None] - rarc[None, :]), axis=1) if len(rarc) else np.full(len(P), 1e9)
        # distance back to the fixed point before and on to the one after; easing by both
        # rather than by the nearer one keeps a short way between two junctions from
        # bending sharply at its middle when it moves
        before = arc[:, None] - jarc[None, :]
        back = np.where(before >= 0, before, np.inf).min(axis=1) if len(jarc) else np.full(len(P), np.inf)
        on = np.where(before <= 0, -before, np.inf).min(axis=1) if len(jarc) else np.full(len(P), np.inf)
        smooth = lambda x: np.clip(x / TAPER, 0, 1) ** 2 * (3 - 2 * np.clip(x / TAPER, 0, 1))
        tang = np.gradient(P, axis=0) if len(P) > 1 else np.array([[1.0, 0.0]])
        tang = nd.gaussian_filter1d(tang, 2.0, axis=0, mode="nearest")
        tang /= np.maximum(np.linalg.norm(tang, axis=1), 1e-9)[:, None]
        normal = np.stack([-tang[:, 1], tang[:, 0]], 1)
        kinds = {ways[j]["kind"] for j, _ in chain}
        has_main = any(_is_main(ways[j]) for j, _ in chain)
        # a link built as a motorway piece that bridges over the motorway stays put like one: moved
        # along the motorway, the Dowse link's overbridge pulled its foot onto the carriageway
        overbridge = not has_main and any(j in over for j, _ in chain)
        # sorted first, so a tie in width (Two Lane Highway and Basic Road) goes the same way
        # every run rather than depending on the order of a set
        kind = max(sorted(kinds), key=lambda k: HALF_WIDTH[k])
        tunnel = all(ways[j]["tunnel"] for j, _ in chain)
        # where along the line each junction it touches lies, so two lines that meet can ease
        # apart from the junction they share
        jpos = {}
        for n, vi in enumerate(vidx):
            if fixed[vi] or key(verts[n]) in junction:
                jpos.setdefault(key(verts[n]), []).append(arc[vi])
        lines.append(dict(chain=chain, verts=verts, owner=owner, vidx=vidx, P0=P, arc=arc, J=J, JR=JR, jpos=jpos,
                          normal=normal, tang=tang, hw=HALF_WIDTH[kind],
                          mob=0.0 if tunnel or overbridge else (MOBILITY[kind] if has_main or kind not in MAINLINE
                                                                else MOBILITY["HighwayRamp"]),
                          long=has_main or "Train Track" in kinds,
                          main=main, wide=bool(kinds & MAINLINE),
                          level=np.array(lev), hws=np.array(hws, float), fork=np.array(fks), shs=np.array(shs, float),
                          touches={key(v) for v in verts if key(v) in junction},
                          clip=(bool(ways[chain[0][0]].get("clip_end" if chain[0][1] else "clip_start")),
                                bool(ways[chain[-1][0]].get("clip_start" if chain[-1][1] else "clip_end"))),
                          ease=smooth(back) * smooth(on),
                          ease_main=_ease(back, MAIN_TAPER) * _ease(on, MAIN_TAPER)))

    offs = [np.zeros(len(l["P0"])) for l in lines]
    _widen(lines, offs)
    jdisp = _crowded(ways, lines, offs, real)
    base = [o.copy() for o in offs]
    asked = [np.zeros(len(l["P0"])) for l in lines]
    allL = np.concatenate([np.full(len(l["P0"]), i) for i, l in enumerate(lines)])
    start = np.cumsum([0] + [len(l["P0"]) for l in lines])
    T = np.concatenate([l["tang"] for l in lines])
    NORM = np.concatenate([l["normal"] for l in lines])
    LEV = np.concatenate([l["level"] for l in lines])
    ARC = np.concatenate([l["arc"] for l in lines])
    JRR = np.concatenate([l["JR"] for l in lines])
    P0 = np.concatenate([l["P0"] for l in lines])
    EASE = np.concatenate([l["ease"] for l in lines])
    HWS = np.concatenate([l["hws"] for l in lines]); SHS = np.concatenate([l["shs"] for l in lines]); MOB = np.array([l["mob"] for l in lines])
    MAIN = np.array([l["main"] for l in lines], bool)
    RAMP = np.array([all(ways[j]["kind"] == "HighwayRamp" for j, _ in l["chain"]) for l in lines], bool)    # which pairs of lines meet at a junction
    meet = np.zeros((len(lines), len(lines)), bool)
    at = {}
    for i, l in enumerate(lines):
        for k in l["touches"]:
            at.setdefault(k, []).append(i)
    for ls in at.values():
        meet[np.ix_(ls, ls)] = True
    shared = {}

    def shared_arcs(i, j):
        """Where the junctions lines i and j share lie along each of them."""
        if (i, j) not in shared:
            ks = lines[i]["touches"] & lines[j]["touches"]
            shared[(i, j)] = (np.array([a for k in ks for a in lines[i]["jpos"][k]]),
                              np.array([a for k in ks for a in lines[j]["jpos"][k]]))
        return shared[(i, j)]
    # the widest piece in use, but never less than the widest of the default build's pieces,
    # so the default build's search, and with it its result, is as it was
    reach = 2 * max(WIDEST_BASE, float(HWS.max()) if len(HWS) else 0.0) + GAP
    # SEP_AT="x,z;x,z" lists, for the lines within 40 m of each point, which lines pushed them and
    # how hard, in the first and last rounds (a diagnostic; sep_moves.py runs separate() uncached)
    trace_at, traced = None, {}
    if os.environ.get("SEP_AT"):
        tp = np.array([[float(c) for c in q.split(",")] for q in os.environ["SEP_AT"].split(";")])
        trace_at = np.isfinite(cKDTree(tp).query(P0, distance_upper_bound=40.0)[0])
    for it in range(iterations):
        P = np.concatenate([l["P0"] + o[:, None] * l["normal"] for l, o in zip(lines, offs)])
        need = np.zeros(len(P))
        pr = cKDTree(P).query_pairs(reach, output_type="ndarray")
        u, v = pr[:, 0], pr[:, 1]
        lu, lv = allL[u], allL[v]
        # the cheap tests first, so the einsum below runs on far fewer pairs: same pairs kept.
        # A bridge and a line on the ground push each other too: side by side they collide in
        # the game unless the deck is 7 to 8 m up, and only bridges at the same level used to
        # push, so the Thorndon viaduct stood over Hutt Road (-2809, 652) and the railway
        # (-3118, 254), and ramp decks put pillars in the lanes below. A tunnel stays out of it,
        # and so do two motorway ramps: at Ngauranga (-715, 4296) the Johnsonville ramp's
        # bridge pushed the off-ramp under it towards its junction, which then rose 4 m in
        # a 70 m cut.
        keep =(lu != lv) & ((LEV[u] == LEV[v]) | ((LEV[u] >= 0) & (LEV[v] >= 0) & ~(RAMP[lu] & RAMP[lv])))
        u, v, lu, lv = u[keep], v[keep], lu[keep], lv[keep]
        keep = ~(np.abs(np.einsum("ij,ij->i", T[u], T[v])) < PARALLEL)
        u, v, lu, lv = u[keep], v[keep], lu[keep], lv[keep]
        want = wanted(HWS[u], SHS[u], HWS[v], SHS[v])
        opp = MAIN[lu] & MAIN[lv] & (np.einsum("ij,ij->i", T[u], T[v]) < 0)
        want[opp] = np.minimum(want[opp], OPPOSED * (HWS[u[opp]] + HWS[v[opp]]))
        # Lines that meet at a junction ease apart from it, so near it they may be closer than
        # their full widths. The gap they want shrinks near the junction they share, and near
        # any place on either line where three or more ways meet, which holds the line still.
        # It does not shrink near a line's own end at a dead end or the map edge. It used to:
        # once SH2's two carriageways shared a node at Melling, their wanted gap also shrank
        # where both end at the map edge, and the southbound carriageway bent across onto the
        # northbound one. Easing only from the shared junction fixes that too, but it moves
        # lines all over the map, and ramps near (-870, 4570) and (-3840, -540) overlap more.
        mi = np.nonzero(meet[lu, lv])[0]
        if len(mi):
            code = lu[mi] * len(lines) + lv[mi]
            # For each pair of points, the distance along each line to the nearest junction the
            # two lines share, all pairs at once. Each pair of lines has its own few shared
            # arcs, so they are laid end to end and each pair of points takes the minimum over
            # its own stretch of them (np.minimum.reduceat).
            codes, which = np.unique(code, return_inverse=True)
            shared_u, shared_v = zip(*[shared_arcs(int(c // len(lines)), int(c % len(lines))) for c in codes])
            dists = []
            for arcs, pt in ((shared_u, u[mi]), (shared_v, v[mi])):
                size = np.array([len(a) for a in arcs])
                first = np.cumsum(size) - size
                flat = np.concatenate(arcs)
                n_each = size[which]
                at = np.cumsum(n_each) - n_each            # where each pair's stretch starts
                rep = np.repeat(np.arange(len(mi)), n_each)
                pick = first[which][rep] + np.arange(int(n_each.sum())) - at[rep]
                dists.append(np.minimum.reduceat(np.abs(ARC[pt][rep] - flat[pick]), at))
            # Two pieces that share a node are another matter from two that only lie side by side:
            # at the node the game cuts each back to where their full widths part
            # (review/game_rules, 2), so a ramp must still open to its full width from its
            # motorway over the taper, as it always has. Left verge on verge all the way from
            # the merge, 17 more merges had cuts of 70 to 140 m (check_net longcut). Beyond the
            # taper the pair comes back, over MERGE_RELAX, to lying verge on verge.
            ds = np.minimum(dists[0], dists[1])
            full = np.where(opp[mi], want[mi], HWS[u[mi]] + HWS[v[mi]] + GAP)
            want[mi] = full + (want[mi] - full) * _ease(ds - TAPER, MERGE_RELAX)
            d = np.minimum(ds, np.minimum(JRR[u[mi]], JRR[v[mi]]))
            want[mi] *= np.minimum(1.0, d / TAPER)
        d = P[u] - P[v]
        dist = np.hypot(d[:, 0], d[:, 1])
        total = MOB[lu] + MOB[lv]
        # Two lines that start side by side must not swap sides. Near a junction where they
        # meet, their wanted gap is small, so a line pushed hard from its other side can slip
        # through, and the push then holds them apart the wrong way round: at Ngauranga the
        # SH1 southbound carriageway crossed its own off-ramp, so the ramp left on the right.
        # A swapped pair is pushed back, each towards the side it started on.
        side0 = np.einsum("ij,ij->i", P0[u] - P0[v], NORM[u])
        along0 = np.einsum("ij,ij->i", P0[u] - P0[v], T[u])
        side = np.einsum("ij,ij->i", d, NORM[u])
        swapped = (side0 * side < 0) & (np.abs(side0) > SIDE_MIN) & (np.abs(side0) > np.abs(along0))
        # How far each point may move to each side before it comes closer than wanted to the
        # line it has on that side (lo and hi, as offsets along its own normal; a point already
        # too close has its limit on the far side of where it is). The spreading below moves a
        # whole stretch of line by the most any point of it asks, and without these limits a
        # stretch pushed off a motorway went through the street on its other side.
        OF = np.concatenate(offs)
        lo = np.full(len(P), -np.inf); hi = np.full(len(P), np.inf)
        room = np.where(side0 * side < 0, -np.abs(side), dist) - want
        beside = np.abs(side0) > np.abs(along0)
        s0v = np.einsum("ij,ij->i", P0[u] - P0[v], NORM[v])
        # Only a line that gives way less readily sets a limit. Two ramps side by side limited
        # each other, so a ramp between its motorway and another ramp sat midway, 6 m short of
        # the motorway, and never pushed the outer ramp, which had room (-826, 4306).
        for pt, m_lo, m_hi in ((u, beside & (side0 > 0) & (MOB[lv] < MOB[lu]), beside & (side0 < 0) & (MOB[lv] < MOB[lu])),
                               (v, beside & (s0v < 0) & (MOB[lu] < MOB[lv]), beside & (s0v > 0) & (MOB[lu] < MOB[lv]))):
            np.maximum.at(lo, pt[m_lo], OF[pt[m_lo]] - room[m_lo])
            np.minimum.at(hi, pt[m_hi], OF[pt[m_hi]] + room[m_hi])
        keep = (~(dist >= want) | swapped) & (total != 0)
        if not keep.any():
            break
        u, v, lu, lv, want, d, dist, total, side0, side, swapped = (
            a[keep] for a in (u, v, lu, lv, want, d, dist, total, side0, side, swapped))
        gap = np.where(swapped, want + np.abs(side), want - dist)
        if trace_at is not None:
            for a_, b_ in ((u, v), (v, u)):
                for k_ in np.nonzero(trace_at[a_])[0]:
                    t_ = (int(allL[a_[k_]]), int(allL[b_[k_]]))
                    if gap[k_] > traced.setdefault(it, {}).get(t_, (0.0,))[0]:
                        traced[it][t_] = (float(gap[k_]), float(want[k_]), bool(swapped[k_]), tuple(P[a_[k_]].round(0)))
        far = dist > 1e-6
        n = np.where(far[:, None], d / np.where(far, dist, 1.0)[:, None], NORM[u])
        n = np.where(swapped[:, None], np.sign(side0)[:, None] * NORM[u], n)
        su = gap * MOB[lu] / total * np.einsum("ij,ij->i", n, NORM[u])
        sv = -gap * MOB[lv] / total * np.einsum("ij,ij->i", n, NORM[v])
        # Each point takes the biggest push it gets from each side, and the two are added. It
        # used to keep only the biggest of all: a ramp squeezed between its motorway and a
        # street, with less room between them than its piece needs, was then thrown clear of
        # whichever pushed harder, round after round, and out the other side of it. The
        # Thorndon on-ramp (-3551, -178) ended 23 m off its line on the wrong side of SH1, and
        # the Tinakori Road on-ramp (-3830, -540) across Tinakori Road. Added, the pushes
        # cancel where the line sits midway in the room there is.
        # A point near a place that holds its line still can hardly move (its ease is small), so
        # what it asks for is never met. Asking on, round after round, it reached MAX_SHIFT, and
        # the spreading below carried that along the line to points that had all the room they
        # needed: a turnout's two tracks, which run together at their points, threw the NIMT
        # 19 m sideways for 300 m at (-1391, 1802), and the track at Kaiwharawhara and Ngaio
        # likewise. Such a point asks in proportion to how far it can move, and not at all under
        # ASK_EASE, and never for more than ASK_MOST times what it has moved and still lacks.
        # Two roads that share a junction are left asking as they always did: it is that asking
        # which opens a merge to the 13 to 17 degrees the game's corner cut needs, and gated like
        # the rest, 13 more merges had cuts of 70 to 200 m (check_net longcut).
        merging = meet[lu, lv] & ~((HWS[u] == HALF_WIDTH["Train Track"]) & (HWS[v] == HALF_WIDTH["Train Track"]))
        gate = lambda pt: np.where(merging, 1.0, np.clip((EASE[pt] - ASK_EASE) / ASK_EASE, 0, 1))
        idx = np.concatenate([u, v]); val = np.concatenate([su * gate(u), sv * gate(v)])
        pos = np.zeros(len(P)); neg = np.zeros(len(P))
        np.maximum.at(pos, idx, val); np.minimum.at(neg, idx, val)
        need = pos + neg
        biggest = np.maximum(pos, -neg)
        free = np.zeros(len(P), bool)
        free[u[merging]] = True; free[v[merging]] = True
        for i, l in enumerate(lines):
            o = need[start[i]:start[i + 1]]
            if not o.any():
                continue
            # the moves asked for so far, at the points that asked for them
            most = np.maximum(np.abs(asked[i]), ASK_MOST * (np.abs(offs[i] - base[i]) + biggest[start[i]:start[i + 1]]))
            most = np.where(free[start[i]:start[i + 1]], MAX_SHIFT, most)
            asked[i] = np.clip(np.clip(asked[i] + 0.5 * o, -most, most), -MAX_SHIFT, MAX_SHIFT)
            # spread them over their neighbours so the line bends gently, keeping the biggest
            # move needed in each stretch. The spreading starts afresh from the moves asked for
            # each round. It used to work on the offset of the round before, so a move spread
            # another SMOOTH metres along the line every round, until a push at one place had
            # shifted the whole line by MAX_SHIFT: at Ngauranga the 1.3 km SH1 southbound
            # carriageway moved 25 m sideways, across its own off-ramp.
            sig = (LONG_SMOOTH if l["long"] else SMOOTH) / STEP
            a = asked[i]
            grow = nd.maximum_filter1d(np.abs(a), int(sig) * 2 + 1) * np.sign(nd.gaussian_filter1d(a, sig))
            o = nd.gaussian_filter1d(grow, (LONG_EASE if l["long"] else EASE_IN) / STEP, mode="nearest")
            new = np.clip(base[i] + o * l["ease"], -MAX_SHIFT, MAX_SHIFT)
            if not l["main"]:
                # no further to either side than there is room, and midway where there is room
                # on neither; the limits are eased along the line so it doesn't step at the end
                # of a short piece beside it
                h, w_ = hi[start[i]:start[i + 1]], lo[start[i]:start[i + 1]]
                tight = w_ > h
                mid = np.where(tight, (np.where(tight, h, 0.0) + np.where(tight, w_, 0.0)) / 2, 0.0)
                h = np.clip(np.where(tight, mid, h), 0, MAX_SHIFT)
                w_ = np.clip(np.where(tight, mid, w_), -MAX_SHIFT, 0)
                run = int(sig * LIMIT_RUN) | 1
                h = nd.gaussian_filter1d(nd.minimum_filter1d(h, run), run / 2.5, mode="nearest")
                w_ = nd.gaussian_filter1d(nd.maximum_filter1d(w_, run), run / 2.5, mode="nearest")
                new = np.clip(new, w_, h)
            offs[i] = new

    if traced:
        name = lambda i: (f"line {i} ({'/'.join(sorted({ways[j]['kind'] for j, _ in lines[i]['chain']}))}, osm "
                          f"{ways[lines[i]['chain'][0][0]].get('osm')}, {lines[i]['arc'][-1]:.0f} m)")
        for it_ in (min(traced), max(traced)):
            print(f"  SEP_AT round {it_}:")
            for (a_, b_), (g_, w_, sw_, p_) in sorted(traced[it_].items(), key=lambda kv: -kv[1][0]):
                print(f"    {name(a_)} short of {name(b_)} by {g_:.1f} m of {w_:.1f} wanted{' (swapped sides)' if sw_ else ''} "
                      f"at {p_}; asked up to {np.abs(asked[a_]).max():.1f}, moved up to {np.abs(offs[a_]).max():.1f}")
    moved = 0.0
    out_pts, disp = {}, {}
    # where each mainline ended up at the points it runs on through
    for l, o in zip(lines, offs):
        if not l["main"]:
            continue
        for n, vi in enumerate(l["vidx"]):
            kv = key(l["verts"][n])
            if kv in mpass:
                q = l["P0"][vi] + o[vi] * l["normal"][vi]
                disp[kv] = (float(q[0] - l["verts"][n][0]), float(q[1] - l["verts"][n][1]))
    for l, o in zip(lines, offs):
        Pn = l["P0"] + o[:, None] * l["normal"]
        moved = max(moved, float(np.max(np.abs(o))))
        if not l["main"]:
            # The ramps (and streets) at a point a mainline carried with it ease across to meet
            # it there, over FOLLOW metres along the line, or less where something else holds
            # the line first, so nothing else they join comes apart. This used to work way by
            # way: a ramp way shorter than FOLLOW had its far end moved and the way joined to it
            # didn't, tearing five ramps 4 to 6 m apart on 5 December (Petone, Horokiwi,
            # Pito-One, Belmont and Pomare).
            arc = l["arc"]
            held = np.array([arc[vi] for n, vi in enumerate(l["vidx"])
                             if key(l["verts"][n]) in junction])
            for n, vi in enumerate(l["vidx"]):
                kv = key(l["verts"][n])
                if kv not in disp:
                    continue
                a0 = arc[vi]
                others = held[np.abs(held - a0) > 1e-6]
                ahead = others[others > a0]
                behind = others[others < a0]
                L_on = min(FOLLOW, float(ahead.min() - a0)) if len(ahead) else FOLLOW
                L_back = min(FOLLOW, float(a0 - behind.max())) if len(behind) else FOLLOW
                s_ = arc - a0
                t = np.where(s_ >= 0, s_ / max(L_on, 1e-6), -s_ / max(L_back, 1e-6))
                t = np.clip(t, 0, 1)
                f = 1 - t * t * (3 - 2 * t)
                Pn = Pn + f[:, None] * np.array(disp[kv])[None, :]
        # each way gets its own stretch of samples, sharing the exact point where two meet
        bounds = [0]
        for n, own in enumerate(l["owner"]):
            if len(own) == 2:
                bounds.append(n)
        bounds.append(len(l["verts"]) - 1)
        for (j, rev), a, b in zip(l["chain"], bounds[:-1], bounds[1:]):
            seg = [tuple(q) for q in Pn[l["vidx"][a]:l["vidx"][b] + 1]]
            for end, vi in ((0, a), (-1, b)):
                kv = key(l["verts"][vi])
                if kv in disp:
                    seg[end] = (l["verts"][vi][0] + disp[kv][0], l["verts"][vi][1] + disp[kv][1])
                elif kv in jdisp:
                    seg[end] = (l["verts"][vi][0] + jdisp[kv][0], l["verts"][vi][1] + jdisp[kv][1])
                elif kv in junction:
                    seg[end] = l["verts"][vi]        # junctions keep their exact value
            out_pts[j] = seg[::-1] if rev else seg
    for j, w in enumerate(ways):
        w["pts"] = out_pts[j]
    print(f"  moved side-by-side lines apart, at most {moved:.0f} m sideways")
    return ways


def _cross(p1, p2, q1, q2):
    r = (p2[0] - p1[0], p2[1] - p1[1]); s = (q2[0] - q1[0], q2[1] - q1[1])
    den = r[0] * s[1] - r[1] * s[0]
    if abs(den) < 1e-9:
        return None
    qp = (q1[0] - p1[0], q1[1] - p1[1])
    t = (qp[0] * s[1] - qp[1] * s[0]) / den
    u = (qp[0] * r[1] - qp[1] * r[0]) / den
    if 0 < t < 1 and 0 < u < 1:
        return t, u
    return None


def _rank(kind):
    """Which line goes over at a crossing: ramps over motorways, roads over railways."""
    return {"HighwayRamp": 3, "Two Lane Highway": 2, "Asymmetric Highway": 2, "Highway": 2,
            "Four Lane Highway": 2, "Basic Road": 2, "Medium Road": 2, "Large Road": 2, "Oneway Road": 2,
            "Large Oneway": 2, "Small 4 Lane Road": 2, "Small 3 Lane 1 Way Road": 2,
            "Small 4 Lane 1 Way Road": 2, "Twoway Bus Only Expressway": 2, "Train Track": 0,
            **{k: 3 for k in ukmotorway.SLIP_ROAD.values()},
            **{k: 2 for k in ukmotorway.MAINLINE}}[kind]


def layer(w):
    """A way's OpenStreetMap layer, or what its bridge or tunnel flag implies when it has none."""
    return w.get("layer", 1 if w["bridge"] else (-1 if w["tunnel"] else 0))


def _crossings(ways):
    """Every place two ways cross in plan, as (i, arc along i, j, arc along j)."""
    segs = []
    for i, w in enumerate(ways):
        arc = 0.0
        for a, b in zip(w["pts"][:-1], w["pts"][1:]):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            segs.append((i, a, b, arc, L)); arc += L
    cells = {}
    for n, (i, a, b, _, _) in enumerate(segs):
        for cx in range(int(min(a[0], b[0]) // 50), int(max(a[0], b[0]) // 50) + 1):
            for cz in range(int(min(a[1], b[1]) // 50), int(max(a[1], b[1]) // 50) + 1):
                cells.setdefault((cx, cz), []).append(n)
    found = set()
    for members in cells.values():
        for x in range(len(members)):
            for y in range(x + 1, len(members)):
                m, n = segs[members[x]], segs[members[y]]
                if m[0] == n[0]:
                    continue
                # The crossing test comes before the test for a shared end, though the answer is
                # the same either way: most pairs don't cross, and rounding the four ends of every
                # pair (key) was most of the time this function took.
                hit = _cross(m[1], m[2], n[1], n[2])
                if hit:
                    # two straight pieces that share an end meet only there: a junction, not a
                    # crossing. Rounding can put the meeting point a hair inside both pieces,
                    # which once lifted SH2 northbound onto a bridge at the Melling intersection.
                    if {key(m[1]), key(m[2])} & {key(n[1]), key(n[2])}:
                        continue
                    found.add((m[0], round(m[3] + hit[0] * m[4], 1), n[0], round(n[3] + hit[1] * n[4], 1)))
    return sorted(found)


TUNNEL_APPROACH = 150.0   # metres either side of a short tunnel that count as its approach
END_SNAP = 8.0            # a crossing this close to a way's end also counts on the way beyond it:
                          # about a ramp's width, since a line crossing that close to the end of
                          # a bridge passes under the deck (the Johnsonville on-ramp crosses
                          # Newlands Road 4 m past the end of its bridge way)
OWN_HOOK = 20.0           # make_networks.UNHOOK: how near a shared end a crossing is only a hook


def _own_hook(ways, lengths, i, si, j, sj):
    """Whether a crossing of ways i and j, at these arcs along them, is only a hook where a
    ramp meets the street stub that carries on from its end (make_networks.link_roads marks
    those "street"): the two share an end and the crossing is within OWN_HOOK of it along
    both. The two can fold over each other there when separate() pushes the corner sideways.
    That is not one road passing over another, so no bridge is wanted: at Ngauranga a
    leftover hook 1.2 m from the Glover Street join became a 170 m bridge carried through the
    join. Other ways that fold where they meet are left to the rules below: skipping two
    ramps folded at Bowen Street lifted more of the junction there, not less."""
    if not (ways[i].get("street") or ways[j].get("street")):
        return False
    Pi, Pj = ways[i]["pts"], ways[j]["pts"]
    for ai, pi in ((si, Pi[0]), (lengths[i] - si, Pi[-1])):
        for aj, pj in ((sj, Pj[0]), (lengths[j] - sj, Pj[-1])):
            if key(pi) == key(pj) and ai < OWN_HOOK and aj < OWN_HOOK:
                return True
    return False


REAL_WIN = 8.0       # the real class of a line at a crossing is read this far either side of it
REACH_PAD = 20.0     # a bridge runs on this far past where the grade first lets it meet the ground
REAL_PAD = 10.0      # and at least this far past the end of the real bridge it stands for
MIN_REACH = 30.0     # the least reach either side of a crossing, enough to span the line under it
GRADE_TOL = 0.5
LEVEL_NEAR = 25.0    # an OpenStreetMap level crossing this close marks a road and a railway
                     # crossing as one
JUNCTION_CLEAR = 30.0  # a bridge ending this close to a junction ends at it or this far past it
AT_GRADE_DY = 2.5    # two lines whose real surfaces are this close where they cross, both on the
                     # ground, cross on the level


def fix_crossings(ways, real=None):
    """Give the line that goes over at each crossing a bridge, carried across joins to
    neighbouring ways but stopping at real junctions.

    Without the real structure (real is None, the default build) the bridge reaches BRIDGE_REACH
    either side. With it (a realstruct.Real, make_networks.py --size-bridges), a road going over a
    line on the ground has a bridge sized for it: each side reaches as far as it takes the road
    to come down from netbuild's CLEARANCE over the ground at the crossing to the ground at
    BRIDGE_GRADE (the grade netbuild plans the deck with), plus REACH_PAD, but at least as far as
    the real bridge it stands for (structure.json's bridge class) plus REAL_PAD, and never more
    than BRIDGE_REACH. A bridge that would end within JUNCTION_CLEAR of a junction ends at it or
    that far past it (still no more than BRIDGE_REACH). Crossings at or beside a short tunnel,
    railways going over, and lines going over another bridge keep BRIDGE_REACH (see below).

    It is an option because it doesn't yet pass the build's checks (6 December). At 6% most
    street bridges need nearly the full reach anyway; at a 10% street grade the bridges came down
    to 247 m on average, but the shorter runs ended among the ramps at Murphy Street, The Terrace
    and the Ewen Bridge approach, adding a kink and two short pieces (check_net), and the steeper
    plan lifted the Hawkestone Street ramps 3 m further over their real surface.

    A road and a railway that cross at an OpenStreetMap level crossing, or where structure.json
    has both on the ground at the same height, really cross on the level. The game makes a level
    crossing only from a node shared by the road and the track, and the two are built from
    separate files, so the road still goes over, on the shortest bridge the grade allows, and
    the crossing is listed. Two roads that structure.json has crossing on the level are left to
    the rules above too: making them a junction (the Hawkestone Street ramps) left a cluster of
    short, steep pieces there."""
    touch, ends, joins = _topology(ways)
    lengths = [_length(w["pts"]) for w in ways]
    marks = {}                                       # way index -> list of (from, to) arc ranges
    if real is not None:
        import netbuild as nb
        import realstruct as rs

    def ahead(i, s, sign, dist):
        """Points along way i from arc s, forwards (sign 1) or backwards, carried on through
        joins to the ways beyond (not tunnels), for about dist metres."""
        P = ways[i]["pts"] if sign > 0 else ways[i]["pts"][::-1]
        s_ = s if sign > 0 else lengths[i] - s
        out, arc = [_at(P, s_)], 0.0
        for a, b in zip(P[:-1], P[1:]):
            arc += math.hypot(b[0] - a[0], b[1] - a[1])
            if arc > s_ + 1e-6:
                out.append(b)
        walked, tip, seen = lengths[i] - s_, key(P[-1]), {i}
        while walked < dist and tip in joins:
            nxt = [(k, st) for k, st in ends[tip] if k not in seen and not ways[k]["tunnel"]]
            if not nxt:
                break
            k, st = nxt[0]
            seen.add(k)
            Q = ways[k]["pts"] if st else ways[k]["pts"][::-1]
            out.extend(Q[1:]); walked += lengths[k]; tip = key(Q[-1])
        return out

    def real_here(i, s):
        """The real classes (a set of indices into realstruct.CLASSES) and the median real surface
        of way i within REAL_WIN of arc s."""
        cls, surf = [], []
        for sign in (1, -1):
            sv, c, y = real.along(ahead(i, s, sign, REAL_WIN), ways[i].get("osm"),
                                  ways[i]["kind"] == "Train Track", step=2.0)
            m = sv <= REAL_WIN
            cls.extend(c[m].tolist()); surf.extend(y[m].tolist())
        surf = [v for v in surf if np.isfinite(v)]
        return {c for c in cls if c != rs.NONE}, (float(np.median(surf)) if surf else math.nan)

    def side_reach(i, s, sign, yc, real_bridge):
        """How far the bridge of way i over a crossing at arc s runs forwards (sign 1) or back."""
        poly = ahead(i, s, sign, BRIDGE_REACH + 60.0)
        if len(poly) < 2:
            return MIN_REACH
        P = np.array(poly, float)
        arc = np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])
        d = np.arange(0.0, arc[-1] + 1e-6, 4.0)
        g = real.ground(np.interp(d, arc, P[:, 0]), np.interp(d, arc, P[:, 1]))
        ok = np.nonzero(g >= yc + nb.CLEARANCE - nb.BRIDGE_GRADE * d - GRADE_TOL)[0]
        out = max(MIN_REACH, min(BRIDGE_REACH, float(d[ok[0]]) + REACH_PAD if len(ok) else BRIDGE_REACH))
        if real_bridge:
            sv, c, _ = real.along(poly, ways[i].get("osm"), ways[i]["kind"] == "Train Track", step=2.0)
            off = np.nonzero((c != rs.BRIDGE) & (c != rs.NONE) & (sv > REAL_WIN))[0]
            out = max(out, min(BRIDGE_REACH, (float(sv[off[0]]) if len(off) else float(sv[-1])) + REAL_PAD))
        # A bridge that would end just short of a junction ends at it, and one that would end
        # just past it runs on JUNCTION_CLEAR beyond, so no piece between the two is shorter
        # than the junction takes (check_net's short, round the Bowen Street ramps)
        for k_, a_ in zip(poly[1:], arc[1:]):
            kk = key(k_)
            if len(touch.get(kk, ())) < 2 or kk in joins:
                continue
            if a_ - JUNCTION_CLEAR < out < a_:
                out = a_
            elif a_ <= out < a_ + JUNCTION_CLEAR:
                out = a_ + JUNCTION_CLEAR
        return min(out, BRIDGE_REACH)
    level_list, sized = [], []

    def mark(i, s0, s1, came_from=None):
        L = lengths[i]
        marks.setdefault(i, []).append((max(0.0, s0), min(L, s1)))
        for at_start, over in ((True, -s0), (False, s1 - L)):
            if over <= 0:
                continue
            tip = key(ways[i]["pts"][0] if at_start else ways[i]["pts"][-1])
            if tip not in joins:
                continue
            for k, k_start in ends[tip]:
                if k == i or k == came_from or ways[k]["tunnel"]:
                    continue
                if ways[k].get("bank"):
                    continue    # really on an embankment up to the bridge's end (forks.py)
                if k_start:
                    mark(k, 0.0, over, i)
                else:
                    mark(k, lengths[k] - over, lengths[k], i)

    # ways leading into a short tunnel go down towards it, so at a crossing the other line goes
    # over them (the Johnsonville southbound on-ramp dives under the motorway this way)
    approach = set()

    def walk(i, tip, left):
        for k, k_start in ends.get(tip, []):
            if k == i or ways[k]["tunnel"] or k in approach:
                continue
            approach.add(k)
            far = key(ways[k]["pts"][-1] if k_start else ways[k]["pts"][0])
            if left > lengths[k] and far in joins:
                walk(k, far, left - lengths[k])
    for i, w in enumerate(ways):
        if w["tunnel"] and lengths[i] < LONG_TUNNEL:
            for p in (w["pts"][0], w["pts"][-1]):
                walk(i, key(p), TUNNEL_APPROACH)

    # A line is cut into one way per stretch of bridge, tunnel or layer, so a crossing can land
    # on (or a hair from) the point where a bridge way meets the ground way beyond it.
    # _crossings then finds it against only one of the two, often the ground way. At Ngauranga
    # that made the SH2-to-SH1 ramp a bridge over the railway, which really crosses SH1 on a
    # bridge above it, and the ramp's height lifted northbound SH1 to 79.5 m. So a way near its
    # end also takes the layer and bridge flag of a way of the same kind that carries the line
    # on from there (tunnels left out, since they say nothing about going over). The search goes
    # on through ways short enough to lie wholly within END_SNAP: at Johnsonville a 2 m way sits
    # between the end of the Newlands Road bridge and the ground way the on-ramp crosses.
    def carried(i, s):
        w = ways[i]
        lay, br = layer(w), w["bridge"]
        # (distance walked from the crossing, end point to look past)
        todo = [(d, p) for d, p in ((s, w["pts"][0]), (lengths[i] - s, w["pts"][-1])) if d <= END_SNAP]
        seen = {i}
        while todo:
            d, p = todo.pop()
            for k, k_start in ends.get(key(p), []):
                if k in seen or ways[k]["kind"] != w["kind"] or ways[k]["tunnel"]:
                    continue
                seen.add(k)
                lay, br = max(lay, layer(ways[k])), br or ways[k]["bridge"]
                if d + lengths[k] <= END_SNAP:
                    todo.append((d + lengths[k], ways[k]["pts"][-1] if k_start else ways[k]["pts"][0]))
        return lay, br

    n, meets = 0, {}
    for i, si, j, sj in _crossings(ways):
        if _own_hook(ways, lengths, i, si, j, sj):
            continue
        wi, wj = ways[i], ways[j]
        if wi["tunnel"] and wj["tunnel"]:
            continue
        (li, bi), (lj, bj) = carried(i, si), carried(j, sj)
        # two streets on the same level that cross are an intersection: OpenStreetMap often
        # leaves out the node, and merging the two halves of a divided road makes crossings of
        # its own. Lifting one over the other made overpasses all over the city centre.
        if (wi["kind"] in STREETS and wj["kind"] in STREETS and li == lj == 0
                and not (bi or bj or wi["tunnel"] or wj["tunnel"])
                and i not in approach and j not in approach):
            p = _at(wi["pts"], si)
            meets.setdefault(i, []).append((si, p))
            meets.setdefault(j, []).append((sj, p))
            continue
        if li != lj and not (wi["tunnel"] or wj["tunnel"]):
            # OpenStreetMap's layers say which is above where two lines really cross
            over, s = (i, si) if li > lj else (j, sj)
        elif (i in approach) != (j in approach) and not (wi["tunnel"] or wj["tunnel"]):
            over, s = (j, sj) if i in approach else (i, si)
        elif wi["tunnel"] or wj["tunnel"]:
            under = i if wi["tunnel"] else j
            if lengths[under] >= LONG_TUNNEL:
                continue                              # deep enough already
            over, s = (j, sj) if under == i else (i, si)
        elif bi != bj:
            over, s = (i, si) if bi else (j, sj)
        elif _rank(wi["kind"]) >= _rank(wj["kind"]):
            over, s = i, si
        else:
            over, s = j, sj
        if (real is None or real.tree is None or wi["tunnel"] or wj["tunnel"]
                or i in approach or j in approach):
            mark(over, s - BRIDGE_REACH, s + BRIDGE_REACH)
            n += 1
            continue
        p = _at(ways[over]["pts"], s)
        (ci, yi), (cj, yj) = real_here(i, si), real_here(j, sj)
        rail = "Train Track" in (wi["kind"], wj["kind"])
        # both really on the ground at the same height, and OpenStreetMap agrees they are level
        flat = bool(ci and cj and ci <= rs.GROUND and cj <= rs.GROUND and abs(yi - yj) < AT_GRADE_DY
                    and li == lj and not (bi or bj))
        level = rail and (flat or real.level_crossing(p, LEVEL_NEAR))
        if level:
            level_list.append((p, wi["kind"], wj["kind"],
                               "level crossing" if real.level_crossing(p, LEVEL_NEAR) else "both at grade"))
        if ways[over]["kind"] == "Train Track" or (bj if over == i else bi):
            # A railway going over keeps the full reach: shortened, the Johnsonville line came
            # off its bridge over Churchill Drive and sank 6 m into the hill beyond, since a
            # track can't climb back fast. So does a line going over another bridge: their
            # heights are planned between the two runs' ends, and a shorter run brought the
            # Thorndon ramps within 6 m of each other.
            mark(over, s - BRIDGE_REACH, s + BRIDGE_REACH)
            n += 1
            continue
        yc = float(real.ground(*p)[0])
        real_bridge = rs.BRIDGE in (ci if over == i else cj) and not level
        back = side_reach(over, s, -1, yc, real_bridge)
        on = side_reach(over, s, 1, yc, real_bridge)
        sized.append(back + on)
        if os.environ.get("NET_DEBUG"):
            print(f"    bridge at ({p[0]:.0f}, {p[1]:.0f}): {ways[over]['kind']} over {ways[j if over == i else i]['kind']}, "
                  f"{back:.0f} m back and {on:.0f} m on{' (real bridge)' if real_bridge else ''}; real classes "
                  f"{sorted(rs.CLASSES[c] for c in ci)} {yi:.1f} and {sorted(rs.CLASSES[c] for c in cj)} {yj:.1f}")
        mark(over, s - back, s + on)
        n += 1

    # a raised roundabout (roundabout.py raises one that is mostly on bridges) is reached by
    # bridges: each road leading off it is a bridge for RING_REACH, coming down from the ring
    rings = {key(p) for w in ways if w.get("rbt") and w["bridge"] for p in (w["pts"][0], w["pts"][-1])}
    for i, w in enumerate(ways):
        if w.get("rbt") or w["tunnel"]:
            continue
        if key(w["pts"][0]) in rings:
            mark(i, 0.0, RING_REACH)
        if key(w["pts"][-1]) in rings:
            mark(i, lengths[i] - RING_REACH, lengths[i])

    for i, pts_at in meets.items():
        ways[i] = dict(ways[i], pts=_insert(ways[i]["pts"], pts_at))
    if meets:
        print(f"  {sum(len(v) for v in meets.values()) // 2} street crossing(s) on the same level made intersections")

    out = []
    for i, w in enumerate(ways):
        if i not in marks:
            out.append(w)
            continue
        rngs = sorted(marks[i])
        merged = [list(rngs[0])]
        for a, b in rngs[1:]:
            if a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        out.extend(_split(w, merged))
    if real is None or real.tree is None:
        print(f"  {n} crossing(s): the line going over has a bridge at least {BRIDGE_REACH:.0f} m each side")
    else:
        print(f"  {n} crossing(s): the line going over has a bridge; {len(sized)} sized from the real structure "
              f"and the grade, {np.mean(sized) if sized else 0:.0f} m long on average (was {2 * BRIDGE_REACH:.0f})")
        for p, ka, kb, why in level_list:
            print(f"    road and railway really crossing on the level ({why}) at ({p[0]:.0f}, {p[1]:.0f}): the "
                  "game can't share a node between the two files, so the road has the shortest bridge")
    return out


STREETS = {"Basic Road", "Medium Road", "Large Road", "Oneway Road", "Large Oneway", "Small 4 Lane Road",
           "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road"}


def _at(pts, s):
    """The point arc length s along pts."""
    for a, b in zip(pts[:-1], pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        if s <= L:
            t = s / max(L, 1e-9)
            return (a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1]))
        s -= L
    return pts[-1]


def _insert(pts, at):
    """pts with each (arc, point) of at put in at its place along the line."""
    out, arc, at = [pts[0]], 0.0, sorted(at)
    k = 0
    for a, b in zip(pts[:-1], pts[1:]):
        L = math.hypot(b[0] - a[0], b[1] - a[1])
        while k < len(at) and at[k][0] < arc + L:
            if math.hypot(at[k][1][0] - out[-1][0], at[k][1][1] - out[-1][1]) > 0.5:
                out.append(at[k][1])
            elif len(out) > 1:
                out[-1] = at[k][1]          # a bend right at the crossing: the crossing takes its place
            k += 1
        arc += L
        out.append(b)
    return out


def _split(w, ranges):
    """Split way w at the ends of each (from, to) arc range, making those stretches bridges."""
    pts = w["pts"]
    arc = [0.0]
    for a, b in zip(pts[:-1], pts[1:]):
        arc.append(arc[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    L = arc[-1]

    def at(s):
        for k in range(len(pts) - 1):
            if arc[k] <= s <= arc[k + 1]:
                t = (s - arc[k]) / max(arc[k + 1] - arc[k], 1e-9)
                return (pts[k][0] + t * (pts[k + 1][0] - pts[k][0]), pts[k][1] + t * (pts[k + 1][1] - pts[k][1]))
        return pts[-1]
    cuts = sorted({c for r in ranges for c in r if 2.0 < c < L - 2.0})
    pieces, last, lastp = [], 0.0, pts[0]
    for c in cuts + [L]:
        cp = pts[-1] if c >= L else at(c)
        inner = [p for p, s in zip(pts, arc) if last < s < c]
        pieces.append((last, c, [lastp] + inner + [cp]))
        last, lastp = c, cp
    out = []
    for n, (a, b, ps) in enumerate(pieces):
        mid = (a + b) / 2
        inside = any(r0 - 1 <= mid <= r1 + 1 for r0, r1 in ranges)
        out.append({**w, "pts": ps, "bridge": w["bridge"] or inside,
                    "clip_start": w["clip_start"] and n == 0, "clip_end": w["clip_end"] and n == len(pieces) - 1})
    return out
