"""Merge divided city roads into one two-way road where their carriageways run close together.

OpenStreetMap draws a divided road as two one-way ways, one per carriageway, often only 5 to
15 m apart. The game's road pieces are 16 m wide or more, so two one-way pieces that close
overlap. Where two one-way city roads run side by side in opposite directions, closer than
PAIR_GAP, for at least MIN_PAIR metres, the stretch becomes one two-way road along the middle.
The carriageways stay apart where they really separate, and meet the merged road in a Y.

OpenStreetMap splits a carriageway into many short ways, so the ways of each carriageway are
first chained end to end, and the pairing is done on the chains. Bridges and tunnels are part
of the chains, so a pair runs on through them, and the merged road is a bridge or tunnel where
either carriageway was.

Two carriageways pair only when they are the same road: a link (a slip lane or turning lane,
highway=*_link) pairs only with a link, and two carriageways that both have a name must have
the same name, or else both a ref and the same ref. Some boulevards have a different name on
each side, like Kent and Cambridge Terraces: those pair too, but only over a long stretch,
NAMED_PAIR metres or more, so a side street never pairs with a main road.

Each stretch of carriageway goes into one merged road at most. Where a carriageway runs beside
two others in turn, the longest pairing takes it first.

A pair stays a pair across a short widening, up to PAIR_KEEP apart for at most GAP_FILL metres,
as at a side street where the carriageways open out round a turning bay. A pair shorter than
MIN_PAIR is still merged when it is the whole of both carriageways, from one junction to the
next, as where a two-way road splits into a short Y to meet a cross road.

A merged stretch stops END_GAP short of a carriageway end at a roundabout, bridge, tunnel or
non-city road, so the road divides before it. A painted roundabout too small to keep (which
roundabout.py turns into a plain junction) counts as an ordinary junction, and a merged road
that reaches it ends on the ring.

Roads that met either carriageway inside a merged stretch are moved onto the middle line. A
road that crossed both carriageways now crosses the middle line at one point, and a short
piece left between the two carriageways disappears. Two short pieces of carriageway left
running both ways between the same two points become one two-way piece, or one point if they
are very short.

Divided highways (SH2's Western Hutt Road, Centennial Highway) are built as one-way highway
pieces and aren't merged, except at an at-grade junction with traffic signals, where a street
runs across the gap between the carriageways. There both carriageways become one Large Road
for SIG_REACH metres either side of the junction, and divide again into the highway pieces
beyond, so the junction is one intersection. Slip lanes that cut its corners are left out.
See _signal_junctions.

Each way is a dict with kind, pts, bridge, tunnel, clip_start, clip_end, and for main roads
"lanes" and "rbt" (roundabout), as make_networks.py builds them. Names come from the
OpenStreetMap data in cache/osm/roads.json, by each way's "osm" id.
"""
import json
import math
import os

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.spatial import cKDTree
import pointkey

try:
    from roundabout import DOT_RADIUS as TINY_RING   # rings smaller than this become a junction
except Exception:                                     # pragma: no cover
    TINY_RING = 6.0

ONEWAY = {"Oneway Road", "Large Oneway", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road"}
PAIR_GAP = 28.0     # carriageways closer than this, centre to centre, are one road
PAIR_KEEP = 40.0    # a pair holds together across a short widening up to this far apart ...
GAP_FILL = 48.0     # ... at most this long
MIN_PAIR = 40.0     # shortest side-by-side stretch worth merging
MIN_WHOLE = 12.0    # shortest pair merged when it is the whole of both carriageways
NAMED_PAIR = 100.0  # carriageways with different names pair only over at least this length
NAME_PREF = 8.0     # a partner with the same name wins over a nearer one without, by this much
STEP = 4.0
ANTI = -0.8         # directions must be at least this opposed (cosine)
CHAIN_TURN = 45.0   # carriageway pieces meeting at a sharper angle than this aren't chained
END_GAP = 20.0      # a merged stretch stops at least this far from a carriageway end at a
                    # roundabout, bridge, tunnel or motorway, so the road divides before it
SNAP_END = 16.0     # a merged stretch this close to an ordinary junction runs on into it
JOIN_GAP = 8.0      # two merged stretches on one carriageway this close are joined end to end
STUB = 3.0          # a piece of carriageway left over shorter than this becomes one point
BESIDE = 14.0            # a leftover piece of carriageway beside a two-way road, with both ends this
                    # close to the road's, goes. At 12 m it hung on a hair: on Aotea Quay the
                    # northbound carriageway's end on the merged road sat 11.6 m from the end of
                    # the two-way southbound way in one build and 12.0 m in the next, and a
                    # 150 m one-way line then wove across the two-way road beside it
TWIN_SHORT = 6.0    # two leftover pieces both ways between the same points, shorter than this,
                    # become one point
CITY = {"Basic Road", "Medium Road", "Large Road", "Oneway Road", "Large Oneway", "Small 4 Lane Road",
        "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road"}
TAPER = 30.0        # each carriageway leaves the merged road over this distance
# At-grade junctions of divided highways, where OpenStreetMap has the traffic signals (the
# Melling Link on SH2, Hutt Road and Centennial Highway): the carriageways become one wide
# two-way road through the junction, so it reads as one intersection.
HIGHWAYS = {"Highway", "Two Lane Highway", "Four Lane Highway"}   # one-way highway pieces
SIG_SPAN = 30.0     # a street across the gap between the carriageways is no longer than this
SIG_REACH = 50.0    # the carriageways are merged within this distance of the junction's centre
SLIP_REACH = 70.0   # a slip lane lying wholly this close to the junction's centre is left out
# The piece through the junction. The game has no two-way highway piece with the same lanes
# each way: Mass Transit's Two and Four Lane Highways are one-way, as the game's own lane list
# shows, and the Asymmetric Highway has 2 lanes one way and 1 the other. So it is Large Road,
# three lanes each way, for city roads and highways alike.
SIGNAL_PIECE = "Large Road"
SIG_ONEWAY = "Oneway Road"   # what a highway carriageway is while it waits to be merged
# Named boulevards: two one-way roads with different names that run side by side too far apart
# for the pairing above (40 to 60 m, with a park strip between), built instead as one wide
# two-way road along the middle. Each is the two names and the area they are looked for in, as
# x from, x to, z from, z to in the true-scale map's game metres (moved onto another map by
# netbuild.Frame.from_true), so a road of the same name elsewhere (there is a
# Cambridge Terrace in Waiwhetu) is left alone. See _boulevards.
BOULEVARDS = [
    # Kent Terrace (southbound) and Cambridge Terrace (northbound), from the Basin Reserve to
    # Courtenay Place: the user asked for them as one road with trees down the middle
    ("Kent Terrace", "Cambridge Terrace", (-3450.0, -2850.0, -3400.0, -2450.0)),
]
# The boulevard's piece, from the base game: 32 m wide like Large Road, three lanes each way,
# with trees in the middle. The way stays a "Large Road" through the rest of the build, which
# has the same width, and carries the piece's name in "piece"; make_networks.py swaps it in
# just before writing the file, so the separation, fillet and check tables need no new entry.
BOULEVARD_PIECE = "Large Road with Tree Median"
BOULEVARD_TRIM = 16.0   # middle-line samples this close to an end are dropped, so it runs
                        # straight into the junction or roundabout at that end
BOULEVARD_SIDE = 4.0    # a cross street's point this far outside either terrace still counts
                        # as between them, and goes
BOULEVARD_JOIN = 16.0   # a cross street meeting the middle line this close to an end joins the end
key = pointkey.key

_TAGS = None


def _road_tags():
    """OpenStreetMap way id -> (name, set of refs, highway class), for every road."""
    global _TAGS
    if _TAGS is None:
        _TAGS = {}
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cache", "osm", "roads.json")
        try:
            for e in json.load(open(path, encoding="utf-8"))["elements"]:
                t = e.get("tags") or {}
                if "highway" in t and "id" in e:
                    refs = frozenset(r.replace(" ", "") for r in t.get("ref", "").split(";") if r.strip())
                    _TAGS[e["id"]] = (t.get("name"), refs, t["highway"])
        except (OSError, ValueError, KeyError):
            pass
    return _TAGS


def _match(a, b):
    """Whether carriageways with OpenStreetMap identities a and b can be the same road: "same"
    by name or ref, "maybe" when nothing says either way, "named" for differently named
    carriageways of the same class, or None."""
    if a[2].endswith("_link") != b[2].endswith("_link"):
        return None
    if a[0] and b[0]:
        if a[0] == b[0]:
            return "same"
        return "named" if a[2] == b[2] else None
    if a[1] and b[1]:
        return "same" if a[1] & b[1] else None
    return "maybe"


def _arclen(P):
    return np.concatenate([[0], np.cumsum(np.hypot(*np.diff(P, axis=0).T))])


def _resample(P):
    s = _arclen(P)
    n = max(2, int(math.ceil(s[-1] / STEP)) + 1)
    sv = np.linspace(0, s[-1], n)
    Q = np.stack([np.interp(sv, s, P[:, 0]), np.interp(sv, s, P[:, 1])], 1)
    T = np.gradient(Q, axis=0)
    T /= np.maximum(np.linalg.norm(T, axis=1), 1e-9)[:, None]
    return Q, T, sv


def _piece(w, pts, **kw):
    out = {k: v for k, v in w.items() if k != "pts"}
    out.update(kw)
    out["pts"] = [tuple(map(float, p)) for p in pts]
    return out


def _dir(a, b):
    d = (b[0] - a[0], b[1] - a[1])
    L = math.hypot(*d) or 1.0
    return d[0] / L, d[1] / L


def _chains(ways, cand):
    """Chain candidate ways end to end where one ends and exactly one carries on."""
    starts, ends = {}, {}
    for i in cand:
        starts.setdefault(key(ways[i]["pts"][0]), []).append(i)
        ends.setdefault(key(ways[i]["pts"][-1]), []).append(i)
    nxt, prv = {}, {}
    for p, ins in ends.items():
        outs = starts.get(p, [])
        if len(ins) != 1 or len(outs) != 1:
            # at a signalised junction a carriageway carries on through the streets that meet it
            sg = {ways[i].get("sig") for i in ins} - {None}
            if len(sg) == 1:
                s_ = sg.pop()
                ins = [i for i in ins if ways[i].get("sig") == s_]
                outs = [i for i in outs if ways[i].get("sig") == s_]
        if len(ins) != 1 or len(outs) != 1 or ins[0] == outs[0]:
            continue
        a, b = ways[ins[0]]["pts"], ways[outs[0]]["pts"]
        u, v = _dir(a[-2], a[-1]), _dir(b[0], b[1])
        if u[0] * v[0] + u[1] * v[1] >= math.cos(math.radians(CHAIN_TURN)):
            nxt[ins[0]], prv[outs[0]] = outs[0], ins[0]
    chains, seen = [], set()
    # chains start at pieces nothing leads into; whatever is left over is a closed loop
    for i in [i for i in cand if i not in prv] + cand:
        if i in seen:
            continue
        c = [i]
        seen.add(i)
        while c[-1] in nxt and nxt[c[-1]] not in seen:
            c.append(nxt[c[-1]])
            seen.add(c[-1])
        chains.append(c)
    return chains


def _tiny_rings(ways, scale=1.0):
    """Point key -> ring number for every point of a roundabout small enough that
    roundabout.py makes it a plain junction, and ring number -> its points."""
    idx = [i for i, w in enumerate(ways) if w.get("rbt")]
    at = {}
    for i in idx:
        for p in (ways[i]["pts"][0], ways[i]["pts"][-1]):
            at.setdefault(key(p), []).append(i)
    seen, ring_of, ring_pts = set(), {}, []
    for i in idx:
        if i in seen:
            continue
        group, todo = set(), [i]
        while todo:
            j = todo.pop()
            if j in group:
                continue
            group.add(j)
            for p in (ways[j]["pts"][0], ways[j]["pts"][-1]):
                todo.extend(at.get(key(p), []))
        seen |= group
        pts = np.array([p for j in sorted(group) for p in ways[j]["pts"]], float)
        r = float(np.mean(np.hypot(*(pts - pts.mean(axis=0)).T)))
        if r < TINY_RING * scale:
            for p in pts:
                ring_of[key(p)] = len(ring_pts)
            ring_pts.append(pts)
    return ring_of, ring_pts


def _usual_lanes(ways, spans, a, b, lanes_of=None):
    """The lanes a carriageway has over most of the stretch from a to b, 1 where not tagged."""
    by = {}
    for i, s0, s1 in spans:
        L = min(b, s1) - max(a, s0)
        if L > 0:
            n = lanes_of(ways[i]) if lanes_of else (ways[i].get("lanes") or 1)
            by[n] = by.get(n, 0.0) + L
    return max(by, key=by.get) if by else 1


def _two_way_kind(lanes):
    return "Large Road" if lanes >= 6 else ("Small 4 Lane Road" if lanes >= 4 else "Basic Road")


class Rules:
    """How merge_close pairs carriageways and what it builds. The city's are CITY_RULES; the UK
    motorway conversion (ukmotorway.py) has its own."""
    def __init__(self, **kw):
        self.__dict__.update(kw)


CITY_RULES = Rules(
    cand=lambda w: w["kind"] in ONEWAY,         # which ways are carriageways
    open=CITY,                                  # a carriageway end where only these meet is "open"
    two_way=CITY - ONEWAY,                      # the two-way pieces a merged road may be
    gap=PAIR_GAP, keep=PAIR_KEEP, gap_fill=GAP_FILL, min_pair=MIN_PAIR, min_whole=MIN_WHOLE,
    named_pair=NAMED_PAIR, end_gap=END_GAP, snap_end=SNAP_END, taper=TAPER,
    match=_match, lanes_of=lambda w: w.get("lanes") or 1, two_way_kind=_two_way_kind,
    label="divided roads")


def _carriageway(w):
    """Whether a way can be one carriageway of a divided road at a signalised junction: a one-way
    city road or highway on the ground, not a ramp, a slip lane or a roundabout."""
    return ((w["kind"] in ONEWAY or w["kind"] in HIGHWAYS) and not w.get("link") and not w.get("rbt")
            and not w["bridge"] and not w["tunnel"] and len(w["pts"]) >= 2)


def _dir_at(P, k):
    """The direction of a polyline at its point k."""
    a, b = P[max(k - 1, 0)], P[min(k + 1, len(P) - 1)]
    return np.array(_dir(a, b))


def _split_circle(P, c, r):
    """Cut a polyline where it crosses the circle round c of radius r: runs of (points, inside)."""
    P = [tuple(map(float, p)) for p in P]
    d = [math.hypot(p[0] - c[0], p[1] - c[1]) for p in P]
    runs, cur, ins = [], [P[0]], d[0] <= r
    for k in range(1, len(P)):
        if (d[k] <= r) != ins:
            # where the straight piece from P[k-1] to P[k] crosses the circle
            a, b = np.array(P[k - 1]), np.array(P[k])
            lo, hi = 0.0, 1.0
            for _ in range(40):
                t = (lo + hi) / 2
                q = a + t * (b - a)
                if (math.hypot(q[0] - c[0], q[1] - c[1]) <= r) == ins:
                    lo = t
                else:
                    hi = t
            q = tuple(map(float, a + lo * (b - a)))
            cur.append(q)
            runs.append((cur, ins))
            cur, ins = [q], not ins
        cur.append(P[k])
    runs.append((cur, ins))
    out = []
    for pts, inside in runs:
        L = float(_arclen(np.array(pts, float))[-1])
        if out and L < 1.0:                  # a sliver: it stays with the run before
            out[-1] = (out[-1][0] + pts[1:], out[-1][1])
        elif L >= 1.0 or not out:
            out.append((pts, inside))
    return out


def _signal_junctions(ways):
    """Find the at-grade junctions of divided highways, and get their carriageways ready to be
    merged into one wide two-way road through the junction.

    OpenStreetMap marks traffic signals on nodes, which the cache doesn't hold, so a junction
    is found by its shape: a short street (a city piece on the ground, no longer than SIG_SPAN)
    runs across the gap between two carriageways of the same road, travelling in opposite
    directions no more than PAIR_GAP apart, and at least one of them is built as a highway
    piece. A median U-turn is a ramp, so it doesn't count. Divided city roads already merge
    through their junctions, so they don't need this.

    Each carriageway is followed both ways from the junction while it stays within SIG_REACH of
    the junction's centre, and cut where it leaves that circle. The part inside is tagged with
    the junction's number ("sig"), and a highway piece there becomes a placeholder one-way city
    road (its own piece is kept in "orig_kind"), so the merging below takes it. The streets
    across the gap are tagged "sigc" and left out of the merging; they end up as one point on
    the middle line. Returns the new list of ways and a description of each junction."""
    tags = _road_tags()
    ident = lambda w: tags.get(w.get("osm"), (None, frozenset(), ""))
    at = {}
    for i, w in enumerate(ways):
        if _carriageway(w):
            for k, p in enumerate(w["pts"]):
                at.setdefault(key(p), []).append((i, k))
    found = []                      # (connector index, carriageway ways at its ends)
    for c, w in enumerate(ways):
        if (w["kind"] not in CITY or w.get("rbt") or w["bridge"] or w["tunnel"] or len(w["pts"]) < 2
                or float(_arclen(np.array(w["pts"], float))[-1]) > SIG_SPAN):
            continue
        p, q = w["pts"][0], w["pts"][-1]
        if math.dist(p, q) > PAIR_GAP:
            continue
        best = None
        for i, ki in at.get(key(p), []):
            for j, kj in at.get(key(q), []):
                if c in (i, j) or i == j:
                    continue
                wi, wj = ways[i], ways[j]
                if wi["kind"] not in HIGHWAYS and wj["kind"] not in HIGHWAYS:
                    continue
                if float(np.dot(_dir_at(wi["pts"], ki), _dir_at(wj["pts"], kj))) >= ANTI:
                    continue
                if _match(ident(wi), ident(wj)) not in ("same", "maybe"):
                    continue
                best = (i, j)
                break
            if best:
                break
        if best:
            found.append((c, best))
    if not found:
        return ways, []
    # connectors close together are one junction
    groups = []
    for c, (i, j) in found:
        m = np.mean(np.array([ways[c]["pts"][0], ways[c]["pts"][-1]], float), axis=0)
        for g in groups:
            if np.hypot(*(g["centre"] - m)) < SIG_SPAN:
                g["conn"].append(c); g["seed"] |= {i, j}
                g["centre"] = np.mean(np.array([p for c2 in g["conn"] for p in (ways[c2]["pts"][0], ways[c2]["pts"][-1])],
                                               float), axis=0)
                break
        else:
            groups.append(dict(centre=m, conn=[c], seed={i, j}))
    starts, ends = {}, {}
    for i, w in enumerate(ways):
        if _carriageway(w):
            starts.setdefault(key(w["pts"][0]), []).append(i)
            ends.setdefault(key(w["pts"][-1]), []).append(i)
    near = lambda w, g: min(np.hypot(*(np.array(w["pts"], float) - g["centre"]).T)) <= SIG_REACH
    conn_of = {c: n for n, g in enumerate(groups) for c in g["conn"]}
    owner = {}
    for n, g in enumerate(groups):
        # follow each carriageway on through the circle, the straightest way on at each end
        todo, mine = list(g["seed"]), set()
        while todo:
            i = todo.pop()
            if i in mine or i in owner or i in conn_of or not near(ways[i], g):
                continue
            mine.add(i)
            P = ways[i]["pts"]
            for pt, nxt, u in ((P[-1], starts, _dir(P[-2], P[-1])), (P[0], ends, _dir(P[0], P[1]))):
                opts = []
                for j in nxt.get(key(pt), []):
                    if j == i or j in conn_of:
                        continue
                    Q = ways[j]["pts"]
                    v = _dir(Q[0], Q[1]) if nxt is starts else _dir(Q[-2], Q[-1])
                    cos = u[0] * v[0] + u[1] * v[1]
                    if cos >= math.cos(math.radians(CHAIN_TURN)):
                        opts.append((cos, j))
                if opts:
                    todo.append(max(opts)[1])
        for i in mine:
            owner[i] = n
    # A slip lane that cuts the corner of the junction, from one of its carriageways to a street
    # that meets it, only clutters it: the junction handles the turn. A slip lane is a run of
    # one-way links joined end to end, lying wholly within SLIP_REACH of the junction's centre.
    # A ramp that carries on further, to or from a motorway, stays.
    is_link = lambda w: w.get("link") and (w["kind"] in ONEWAY or w["kind"] in HIGHWAYS or w["kind"] == "HighwayRamp")
    lk = [i for i, w in enumerate(ways) if is_link(w) and i not in conn_of and i not in owner]
    lat = {}
    for i in lk:
        for p in (ways[i]["pts"][0], ways[i]["pts"][-1]):
            lat.setdefault(key(p), []).append(i)
    on_carriage = {key(p): owner[i] for i in owner for p in ways[i]["pts"]}
    slips, seen = set(), set()
    for i in lk:
        if i in seen:
            continue
        grp, todo = set(), [i]
        while todo:
            j = todo.pop()
            if j in grp:
                continue
            grp.add(j)
            for p in (ways[j]["pts"][0], ways[j]["pts"][-1]):
                todo.extend(lat.get(key(p), []))
        seen |= grp
        js = {on_carriage[key(p)] for j in grp for p in (ways[j]["pts"][0], ways[j]["pts"][-1])
              if key(p) in on_carriage}
        if len(js) != 1:
            continue
        c_ = groups[next(iter(js))]["centre"]
        if all(np.hypot(*(np.array(ways[j]["pts"], float) - c_).T).max() <= SLIP_REACH for j in grp):
            slips |= grp
            groups[next(iter(js))].setdefault("slips", []).extend(ways[j].get("osm") for j in grp)
    # A slip lane may have been all that held a street stub, which link_roads adds where a ramp
    # leads to a street that isn't otherwise built. With the slip gone the stub would stand on
    # its own. At Melling the slip from SH2 into Harbour View Road went, and in Wellington that
    # road meets SH2 at the signals, so the stub is carried on to the junction instead. It ends
    # where the street on the far side meets the carriageways, the meeting point nearest the
    # junction's centre, so the merging below moves both onto the same point of the middle line
    # and the junction is one node. Without such a street it ends at the end of a street across
    # the gap nearest the centre.
    after = {}
    for i, w in enumerate(ways):
        if i not in slips:
            for p in {key(p) for p in w["pts"]}:
                after.setdefault(p, []).append(i)
    extend = {}
    for n, g in enumerate(groups):
        loose = {key(p) for j in slips for p in (ways[j]["pts"][0], ways[j]["pts"][-1])
                 if np.hypot(*(np.array(p, float) - g["centre"])) <= SLIP_REACH}
        mine = [i for i in owner if owner[i] == n]
        far = {key(p) for i in mine for p in ways[i]["pts"]
               if any(j not in mine and j not in conn_of and key(p) in (key(ways[j]["pts"][0]), key(ways[j]["pts"][-1]))
                      for j in after.get(key(p), []))}
        if not far:
            far = {key(p) for c in g["conn"] for p in (ways[c]["pts"][0], ways[c]["pts"][-1])}
        for q in loose:
            stubs = after.get(q, [])
            if len(stubs) != 1 or not ways[stubs[0]].get("street"):
                continue
            s = stubs[0]
            P = ways[s]["pts"]
            if q not in (key(P[0]), key(P[-1])) or s in extend:
                continue
            to = min(far - {q}, key=lambda f: math.dist(f, g["centre"]), default=None)
            if to is None:
                continue
            extend[s] = [to] + list(P) if key(P[0]) == q else list(P) + [to]
            g["stubs"] = g.get("stubs", 0) + 1
    out, info = [], []
    for i, w in enumerate(ways):
        if i in slips:
            continue
        if i in extend:
            out.append({**w, "pts": extend[i]})
            continue
        if i in conn_of:
            out.append({**w, "sigc": conn_of[i]})
            continue
        if i not in owner:
            out.append(w)
            continue
        g = groups[owner[i]]
        for pts, inside in _split_circle(w["pts"], g["centre"], SIG_REACH):
            part = _piece(w, pts, clip_start=w["clip_start"] and key(pts[0]) == key(w["pts"][0]),
                          clip_end=w["clip_end"] and key(pts[-1]) == key(w["pts"][-1]))
            if inside:
                part["sig"] = owner[i]
                if w["kind"] in HIGHWAYS:
                    part["orig_kind"], part["kind"] = w["kind"], SIG_ONEWAY
            out.append(part)
    # where OpenStreetMap splits a carriageway inside the circle and nothing else meets it there,
    # its pieces become one way, so the carriageway leaves the merged road in one smooth taper
    use = {}
    for w in out:
        for p in {key(p) for p in w["pts"]}:
            use[p] = use.get(p, 0) + 1
    joined = True
    while joined:
        joined = False
        st = {key(w["pts"][0]): k for k, w in enumerate(out) if w.get("sig") is not None}
        for k, w in enumerate(out):
            if w.get("sig") is None:
                continue
            e = key(w["pts"][-1])
            k2 = st.get(e)
            if (k2 is None or k2 == k or use.get(e) != 2 or out[k2]["sig"] != w["sig"]
                    or (out[k2]["kind"], out[k2].get("orig_kind")) != (w["kind"], w.get("orig_kind"))
                    or (out[k2]["bridge"], out[k2]["tunnel"]) != (w["bridge"], w["tunnel"])):
                continue
            w2 = out[k2]
            out[k] = _piece(w, list(w["pts"]) + list(w2["pts"][1:]), clip_end=w2["clip_end"])
            out[k2] = None
            out = [x for x in out if x is not None]
            joined = True
            break
    for n, g in enumerate(groups):
        names = sorted({str(ident(ways[i])[0] or "/".join(sorted(ident(ways[i])[1])) or "unnamed")
                        for i in g["seed"]})
        info.append(f"({g['centre'][0]:.0f}, {g['centre'][1]:.0f}) {' / '.join(names)}, "
                    f"{len(g['conn'])} street(s) across the gap"
                    + (f", slip lane(s) left out: osm {sorted(set(g['slips']), key=str)}" if g.get("slips") else "")
                    + (f", {g['stubs']} street stub(s) from them carried on to the junction" if g.get("stubs") else ""))
    return out, info


def _restore(ways):
    """A highway carriageway at a signalised junction that wasn't merged, or the stretch of it
    that leads away from the merged road, is a highway piece again."""
    for w in ways:
        if "orig_kind" in w:
            k_ = w.pop("orig_kind")
            if w["kind"] == SIG_ONEWAY:
                w["kind"] = k_
        w.pop("sig", None)
        w.pop("sigc", None)
    return ways


def _nearest_on(P, q):
    """The point of polyline P nearest q: (distance, index of the piece it lies on, the point)."""
    best = None
    for k in range(len(P) - 1):
        a, b = np.array(P[k], float), np.array(P[k + 1], float)
        d = b - a
        t = float(np.clip(np.dot(q - a, d) / max(float(np.dot(d, d)), 1e-9), 0.0, 1.0))
        p = a + t * d
        dist = float(np.hypot(*(p - q)))
        if best is None or dist < best[0]:
            best = (dist, k, tuple(map(float, p)))
    return best


RING_CORNER = 12.0     # a ring's corner is rounded off over this distance either side of it
RING_BEND = 15.0       # ... when it bends more sharply than this, in degrees


def _round_ring_corner(ways, k):
    """Round off the corner of a roundabout at point k, when only two ring ways meet there,
    one ending and one starting, and they bend more than RING_BEND: the points within
    RING_CORNER either side are replaced by a curve, with the node between the two ways at its
    middle."""
    at = [i for i, w in enumerate(ways) if any(key(p) == k for p in w["pts"])]
    w_in = [i for i in at if ways[i].get("rbt") and key(ways[i]["pts"][-1]) == k]
    w_out = [i for i in at if ways[i].get("rbt") and key(ways[i]["pts"][0]) == k]
    if len(at) != 2 or len(w_in) != 1 or len(w_out) != 1:
        return ways
    P, Q = np.array(ways[w_in[0]]["pts"], float), np.array(ways[w_out[0]]["pts"], float)
    u, v = _dir(P[-2], P[-1]), _dir(Q[0], Q[1])
    if math.degrees(math.acos(max(-1.0, min(1.0, u[0] * v[0] + u[1] * v[1])))) <= RING_BEND:
        return ways
    sp, sq = _arclen(P), _arclen(Q)
    r = min(RING_CORNER, 0.4 * sp[-1], 0.4 * sq[-1])
    back = np.array([np.interp(sp[-1] - r, sp, P[:, 0]), np.interp(sp[-1] - r, sp, P[:, 1])])
    fwd = np.array([np.interp(r, sq, Q[:, 0]), np.interp(r, sq, Q[:, 1])])
    # a quadratic curve from back to fwd with the corner as its control point
    bez = lambda t: (1 - t) ** 2 * back + 2 * t * (1 - t) * P[-1] + t ** 2 * fwd
    node = tuple(map(float, bez(0.5)))
    new_in = [tuple(p) for p, s in zip(P, sp) if s < sp[-1] - r - 0.5] + [tuple(back)] + \
        [tuple(bez(t)) for t in (0.2, 0.35)] + [node]
    new_out = [node] + [tuple(bez(t)) for t in (0.65, 0.8)] + [tuple(fwd)] + \
        [tuple(q) for q, s in zip(Q, sq) if s > r + 0.5]
    ways = list(ways)
    ways[w_in[0]] = _piece(ways[w_in[0]], new_in)
    ways[w_out[0]] = _piece(ways[w_out[0]], new_out)
    return ways


def _boulevards(ways, frame=None):
    """Build each pair of roads in BOULEVARDS as one two-way road along the middle between them.

    The ways of each road inside its area are chained end to end into one line each. The
    middle line runs halfway between the two: each point of the first road is paired with the
    nearest point of the second, and the midpoints are smoothed. At each end the two roads'
    end points become one point, halfway between them, or, where both end on a roundabout,
    the point of the ring nearest halfway, which becomes a node of the ring.

    Every other road that met either road moves onto the middle line. Its points on the two
    roads, and any of its points lying between them, become one point of the middle line, the
    one nearest where it met them. Points joined by a short street that only crosses the
    strip between the two roads are one junction, so a street that crossed both roads now
    crosses the middle line once, and the piece between them goes. A street meeting the middle
    line within BOULEVARD_JOIN of an end joins the end.

    The new road is a Large Road, three lanes each way, with "piece" set to BOULEVARD_PIECE.
    It is left out, and the two roads kept, if either is not one unbroken line on the ground."""
    tags = _road_tags()
    name = lambda w: tags.get(w.get("osm"), (None,))[0]
    for a_name, b_name, (x0, x1, z0, z1) in BOULEVARDS:
        if frame is not None:
            (x0, x1), (z0, z1) = frame.from_true((x0, x1), (z0, z1))
            x0, x1, z0, z1 = float(x0), float(x1), float(z0), float(z1)
        inside = lambda w: all(x0 <= p[0] <= x1 and z0 <= p[1] <= z1 for p in w["pts"])
        lines, idx_all = [], set()
        for nm in (a_name, b_name):
            idx = [i for i, w in enumerate(ways)
                   if name(w) == nm and not w.get("rbt") and len(w["pts"]) >= 2 and inside(w)]
            ch = _chains(ways, idx) if idx else []
            if len(ch) != 1 or any(ways[i]["bridge"] or ways[i]["tunnel"] for i in idx):
                print(f"  boulevard {a_name} and {b_name}: {nm} is not one line on the ground "
                      f"({len(ch)} pieces), so both are left as they are")
                break
            P = [tuple(ways[ch[0][0]]["pts"][0])]
            for i in ch[0]:
                P.extend(tuple(p) for p in ways[i]["pts"][1:])
            lines.append((ch[0], np.array(P, float)))
            idx_all |= set(idx)
        else:
            ways = _boulevard(ways, a_name, b_name, lines, idx_all)
    return ways


def _boulevard(ways, a_name, b_name, lines, idx_all):
    """Lay one boulevard: see _boulevards."""
    (ca, A), (cb, B) = lines
    # run both lines the same way
    if (np.hypot(*(A[0] - B[-1])) + np.hypot(*(A[-1] - B[0]))
            < np.hypot(*(A[0] - B[0])) + np.hypot(*(A[-1] - B[-1]))):
        B = B[::-1]
    QA, _, _ = _resample(A)
    QB, _, _ = _resample(B)
    tb = cKDTree(QB)
    d, j = tb.query(QA)
    # the middle line: halfway from each point of the first road to the nearest of the second,
    # leaving out points paired with the second road's very end
    raw = [((q + QB[jj]) / 2, dd / 2) for q, dd, jj in zip(QA, d, j) if 0 < jj < len(QB) - 1]
    R = np.array([m for m, _ in raw], float)
    # each end of the road: one point halfway between the two roads' ends, or on the ring
    ring_at = {}
    for i, w in enumerate(ways):
        if w.get("rbt"):
            for p in w["pts"]:
                ring_at.setdefault(key(p), set()).add(i)
    ends, on_ring = [], []
    for pa, pb in ((A[0], B[0]), (A[-1], B[-1])):
        c = (pa + pb) / 2
        rw = ring_at.get(key(pa), set()) | ring_at.get(key(pb), set())
        if not rw:
            ends.append(c)
            on_ring.append(False)
            continue
        # The road meets the ring where its own line carries on to it, so it runs straight in:
        # the line's direction is taken from its points BOULEVARD_TRIM and twice that from
        # halfway between the two ends, and the nearest crossing of the ring's ways at the two
        # ends, ahead, is the end. Failing that, the ring's point nearest halfway.
        best = None
        if len(R) >= 2:
            dc = np.hypot(*(R - c).T)
            m1 = R[int(np.argmin(np.abs(dc - BOULEVARD_TRIM)))]
            m2 = R[int(np.argmin(np.abs(dc - 2 * BOULEVARD_TRIM)))]
            u = m1 - m2
            if np.hypot(*u) > 1.0:
                u = u / np.hypot(*u)
                for i in rw:
                    P = np.array(ways[i]["pts"], float)
                    for k in range(len(P) - 1):
                        a_, b_ = P[k], P[k + 1]
                        M = np.array([[u[0], a_[0] - b_[0]], [u[1], a_[1] - b_[1]]])
                        if abs(np.linalg.det(M)) < 1e-9:
                            continue
                        t, f = np.linalg.solve(M, a_ - m1)
                        if t > 0 and 0 <= f <= 1 and (best is None or t < best[0]):
                            best = (float(t), k, tuple(map(float, a_ + f * (b_ - a_))), i)
        if best is None or best[0] > 3 * BOULEVARD_TRIM:
            best = min((_nearest_on(ways[i]["pts"], c) + (i,) for i in rw), key=lambda b: b[0])
        _, k, q, i = best
        # made a node of the ring, or the ring's own point when it has one close by
        P = list(ways[i]["pts"])
        near = [m for m in (k, k + 1) if math.dist(P[m], q) < 3.0]
        if near:
            q = tuple(P[near[0]])
        else:
            ways[i] = {**ways[i], "pts": P[:k + 1] + [q] + P[k + 1:]}
        ends.append(np.array(q, float))
        on_ring.append(True)
    # leave out points near either end, so the line runs straight into it
    far = [min(np.hypot(*(m - ends[0])), np.hypot(*(m - ends[1]))) >= BOULEVARD_TRIM for m, _ in raw]
    mid = [m for (m, _), f in zip(raw, far) if f]
    half = [h for (_, h), f in zip(raw, far) if f]
    mid = np.array([ends[0]] + mid + [ends[1]], float)
    half = np.array([np.hypot(*(A[0] - B[0])) / 2] + half + [np.hypot(*(A[-1] - B[-1])) / 2])
    sm = gaussian_filter1d(mid, 3.0, axis=0, mode="nearest")
    sm[0], sm[-1] = mid[0], mid[-1]
    # points nearly on top of each other after smoothing go, but never the ends
    keep = [0] + [t for t in range(1, len(sm) - 1) if np.hypot(*(sm[t] - sm[t - 1])) >= 1.0
                  and np.hypot(*(sm[t] - sm[-1])) >= 1.0] + [len(sm) - 1]
    mid, half = sm[keep], half[keep]
    mtree = cKDTree(mid)

    # points of other roads on the two roads, or lying between them
    terr = {key(p) for i in idx_all for p in ways[i]["pts"]}
    def strip(p):
        dist, t = mtree.query(p)
        return key(p) in terr or dist <= half[t] + BOULEVARD_SIDE
    # meeting points joined through the strip are one junction: a union-find over point keys
    parent = {}
    def find(u):
        parent.setdefault(u, u)
        while parent[u] != u:
            u = parent[u]
        return u
    def union(u, v):
        ru, rv = find(u), find(v)
        if ru != rv:
            parent[ru] = rv
    END = [("end", 0), ("end", 1)]
    for e, (pa, pb) in enumerate(((A[0], B[0]), (A[-1], B[-1]))):
        union(key(pa), END[e]); union(key(pb), END[e])
    runs_of, drop = {}, set()
    for i, w in enumerate(ways):
        if i in idx_all or w.get("rbt") or not any(key(p) in terr for p in w["pts"]):
            continue
        P = w["pts"]
        runs, k = [], 0
        while k < len(P):
            if not strip(P[k]):
                k += 1
                continue
            m = k
            while m + 1 < len(P) and strip(P[m + 1]):
                m += 1
            if any(key(p) in terr for p in P[k:m + 1]):
                runs.append((k, m))
                find(key(P[k]))    # a run of one point still needs a group of its own
                for p in P[k + 1:m + 1]:
                    union(key(P[k]), key(p))
            k = m + 1
        runs_of[i] = runs
        if len(runs) == 1 and runs[0] == (0, len(P) - 1):
            drop.add(i)            # wholly between the two roads: a piece of a cross street
    # where each group of meeting points joins the middle line
    groups = {}
    for u in list(parent):
        if u in terr:
            groups.setdefault(find(u), []).append(u)
    junction = {find(END[0]): tuple(map(float, mid[0])), find(END[1]): tuple(map(float, mid[-1]))}
    s = _arclen(mid)
    for g, members in groups.items():
        if g in junction:
            continue
        # the point of the middle line nearest the middle of where the street met the roads
        c = np.mean(np.array(members, float), axis=0)
        t = int(mtree.query(c)[1])
        if s[t] < BOULEVARD_JOIN:
            t = 0
        elif s[-1] - s[t] < BOULEVARD_JOIN:
            t = len(mid) - 1
        junction[g] = tuple(map(float, mid[t]))
    out, crossed = [], 0
    for i, w in enumerate(ways):
        if i in idx_all or i in drop:
            continue
        if i not in runs_of or not runs_of[i]:
            out.append(w)
            continue
        P, Q, k = w["pts"], [], 0
        for a, b in runs_of[i]:
            Q.extend(P[k:a])
            Q.append(junction[find(key(P[a]))])
            k = b + 1
        Q.extend(P[k:])
        Q = [tuple(map(float, q)) for n_, q in enumerate(Q) if n_ == 0 or key(q) != key(Q[n_ - 1])]
        if len(Q) < 2:
            continue
        crossed += 1
        out.append(_piece(w, Q))
    road = _piece(ways[ca[0]], mid, kind="Large Road", piece=BOULEVARD_PIECE, lanes=6, oneway=False, rbt=False,
                  link=False, bridge=False, tunnel=False, layer=0, clip_start=False, clip_end=False)
    out.append(road)
    # Where a terrace met a roundabout that the new road no longer meets there, the ring often
    # has a corner, drawn in OpenStreetMap for the road that joined it (at the Basin Reserve,
    # 37 degrees where Kent Terrace came in). With nothing joining it any more, the corner is
    # rounded off, so the ring doesn't bend sharply between two of its pieces.
    for e, on in enumerate(on_ring):
        if on:
            for p in ((A[0], B[0]), (A[-1], B[-1]))[e]:
                out = _round_ring_corner(out, key(p))
    print(f"  boulevard: {a_name} and {b_name} built as one {BOULEVARD_PIECE}, {s[-1]:.0f} m along the "
          f"middle between them, {len(idx_all)} carriageway pieces replaced; {crossed} road(s) moved onto it "
          f"at {len(set(junction.values()))} point(s) including its ends"
          + (", one end on a roundabout" if sum(on_ring) == 1 else ", both ends on roundabouts" if all(on_ring) else "")
          + f"; {len(drop)} piece(s) between the two left out")
    return out


def merge_pairs(ways, frame=None):
    """frame: the map's netbuild.Frame, to find the named boulevards on it (the true-scale map
    when None)."""
    ways = _boulevards(ways, frame)
    ways, sig_info = _signal_junctions(ways)
    for s in sig_info:
        print(f"  signalised junction of a divided highway, built as one {SIGNAL_PIECE} through it: {s}")
    return merge_close(ways, CITY_RULES, frame.scale if frame is not None else 1.0)


def merge_close(ways, R, scale=1.0):
    """Merge carriageways that run close together, by the rules R (CITY_RULES, or the UK
    motorway rules in ukmotorway.py): which ways are carriageways, how close they must be and
    for how long, and what the merged road is built as. scale: the map's scale (frame.scale),
    for the size of a roundabout small enough to become a junction."""
    cand = [i for i, w in enumerate(ways) if R.cand(w) and not w.get("rbt") and len(w["pts"]) >= 2
            and w.get("sigc") is None]
    if not cand:
        return _restore(ways)
    tags = _road_tags()
    ident = [tags.get(w.get("osm"), (None, frozenset(), "")) for w in ways]
    chains = _chains(ways, cand)
    # each chain's points, and where each of its ways starts and ends along it
    cpts, spans = [], []
    for c in chains:
        P = [tuple(ways[c[0]]["pts"][0])]
        sp, s0 = [], 0.0
        for i in c:
            W = ways[i]["pts"]
            P.extend(tuple(p) for p in W[1:])
            L = float(_arclen(np.array(W, float))[-1])
            sp.append((i, s0, s0 + L))
            s0 += L
        cpts.append(np.array(P, float))
        spans.append(sp)
    samp = [_resample(P) for P in cpts]
    allQ = np.concatenate([S[0] for S in samp])
    allT = np.concatenate([S[1] for S in samp])
    owner = np.concatenate([np.full(len(S[0]), n) for n, S in enumerate(samp)])
    first = np.concatenate([[0], np.cumsum([len(S[0]) for S in samp])])
    # the way each sample lies on
    allW = np.concatenate([np.array([i for i, _, _ in spans[n]])[
        np.minimum(np.searchsorted(np.array([b for _, _, b in spans[n]]), S[2] - 1e-6), len(spans[n]) - 1)]
        for n, S in enumerate(samp)])
    tree = cKDTree(allQ)

    # A carriageway end is "open" when only city streets meet there: a merged road can run
    # into that junction. It is "ring" when it is on a roundabout small enough to become a
    # junction: a merged road can end on the ring. Near any other end (a roundabout, bridge,
    # tunnel, motorway or ramp) samples take no part, so the road divides before it.
    at_pt = {}
    for i, w in enumerate(ways):
        for p in w["pts"]:
            at_pt.setdefault(key(p), set()).add(i)
    ring_of, ring_pts = _tiny_rings(ways, scale)

    def end_state(p, own):
        others = [j for j in at_pt.get(key(p), ()) if j not in own]
        if any(ways[j].get("rbt") for j in others) and key(p) in ring_of:
            if all(ways[j]["kind"] in R.open and not ways[j]["bridge"] and not ways[j]["tunnel"] for j in others):
                return ("ring", ring_of[key(p)])
            return (None, None)
        if all(ways[j]["kind"] in R.open and not ways[j].get("rbt") and not ways[j]["bridge"]
               and not ways[j]["tunnel"] for j in others):
            return ("open", None)
        return (None, None)

    ends_state = []
    for c, P in zip(chains, cpts):
        own = set(c)
        ends_state.append((end_state(P[0], own), end_state(P[-1], own)))
    joinable = lambda e, f: e[0] is not None and e == f
    allS = np.concatenate([S[2] for S in samp])
    allL = np.concatenate([np.full(len(S[2]), S[2][-1]) for S in samp])
    o0 = np.concatenate([np.full(len(S[2]), ends_state[n][0][0] is not None) for n, S in enumerate(samp)])
    o1 = np.concatenate([np.full(len(S[2]), ends_state[n][1][0] is not None) for n, S in enumerate(samp)])
    inner = ((allS >= R.end_gap) | o0) & ((allS <= allL - R.end_gap) | o1)
    # With rules that say so (the UK motorways), a merged road also stops short of a point in the
    # middle of a carriageway where a ramp or a one-way road meets that carriageway alone. On a
    # two-way piece that road would meet both directions at one node, and the game sends cars
    # along every lane there, across the median. Stopping short leaves the carriageway one-way
    # where the ramp meets it, as in the default build.
    split = getattr(R, "split", None)
    if split is not None:
        chain_of = {i: n for n, c in enumerate(chains) for i in c}
        cut_at = []
        for n, (c, P) in enumerate(zip(chains, cpts)):
            own = set(c)
            for k in range(1, len(P) - 1):
                for j in at_pt.get(key(P[k]), ()):
                    if j in own or not split(ways[j]):
                        continue
                    # a road that also meets another carriageway close by joins the two: it is
                    # a crossing or a link between them, which the merge handles
                    if any(o != j and chain_of.get(o, n) != n and math.hypot(p[0] - P[k][0], p[1] - P[k][1]) < 2 * R.keep
                           for p in ways[j]["pts"] for o in at_pt.get(key(p), ())):
                        continue
                    cut_at.append(P[k])
                    # and on along the road while it runs beside the carriageway, so that the
                    # two-way piece starts again only where the road is clear of it
                    W = np.array(ways[j]["pts"], float)
                    if key(W[0]) != key(P[k]):
                        W = W[::-1]
                    Q = _resample(W)[0]
                    d = cKDTree(samp[n][0]).query(Q)[0]
                    far = np.nonzero(d > R.split_reach)[0]
                    cut_at.extend(map(tuple, Q[1:far[0] if len(far) else len(Q)]))
                    break
        # the samples of every carriageway near those points take no part, the other
        # carriageway's too, or it would carry its pairing on across the gap
        for idxs in tree.query_ball_point(np.array(cut_at, float).reshape(-1, 2), R.split_gap):
            inner[idxs] = False

    match_memo = {}

    def match(i, j):
        k_ = (i, j)
        if k_ not in match_memo:
            s_ = ways[i].get("sig")
            match_memo[k_] = "same" if s_ is not None and s_ == ways[j].get("sig") else R.match(ident[i], ident[j])
        return match_memo[k_]

    # for each sample of each chain, the best opposed sample of another chain within PAIR_GAP,
    # and the nearest of each other chain within PAIR_KEEP
    partner, soft, near = [], [], []
    for n, (Q, T, _) in enumerate(samp):
        best = np.full(len(Q), -1)
        sft = np.zeros(len(Q), bool)
        nr = [None] * len(Q)
        for k, idxs in enumerate(tree.query_ball_point(Q, R.keep)):
            g = first[n] + k
            if not inner[g]:
                continue
            by, top = {}, None
            for j in idxs:
                if owner[j] == n or not inner[j] or float(np.dot(T[k], allT[j])) >= ANTI:
                    continue
                m_ = match(allW[g], allW[j])
                if m_ is None:
                    continue
                d = float(np.hypot(*(allQ[j] - Q[k])))
                o = int(owner[j])
                if o not in by or d < by[o][1]:
                    by[o] = (j, d, m_ == "named")
                # the same name counts for most, then the same class of road
                score = (d + (0.0 if m_ == "same" else NAME_PREF)
                         + (0.0 if ident[allW[g]][2] == ident[allW[j]][2] else NAME_PREF / 2))
                if d <= R.gap and (top is None or score < top[0]):
                    top = (score, j, m_ == "named")
            if top:
                best[k], sft[k] = top[1], top[2]
            nr[k] = by
        partner.append(best)
        soft.append(sft)
        near.append(nr)

    # runs of each chain with the same partner chain all along, joined across short widenings
    cands = []
    for n in range(len(samp)):
        b, sv = partner[n], samp[n][2]
        runs, k = [], 0
        while k < len(b):
            if b[k] < 0:
                k += 1
                continue
            m, other = k, int(owner[b[k]])
            while m + 1 < len(b) and b[m + 1] >= 0 and owner[b[m + 1]] == other:
                m += 1
            runs.append([k, m, other])
            k = m + 1
        joined = []
        for r in runs:
            if joined and joined[-1][2] == r[2] and sv[r[0]] - sv[joined[-1][1]] <= R.gap_fill:
                gap = range(joined[-1][1] + 1, r[0])
                if all(near[n][t] and r[2] in near[n][t] for t in gap):
                    for t in gap:
                        j, _, s_ = near[n][t][r[2]]
                        b[t], soft[n][t] = j, s_
                    joined[-1][1] = r[1]
                    continue
            joined.append(list(r))
        cands += [(n, k, m, other) for k, m, other in joined]

    def accept(n, k, m, other):
        sv, svo = samp[n][2], samp[other][2]
        L = sv[m] - sv[k]
        if soft[n][k:m + 1].any() and L < R.named_pair:
            return False
        if L >= R.min_pair:
            return True
        # a short pair is merged only when it is the whole of both carriageways
        po = [int(partner[n][t]) - first[other] for t in (k, m)]
        a_o, b_o = svo[min(po)], svo[max(po)]
        return (L >= R.min_whole and sv[k] < R.snap_end and sv[-1] - sv[m] < R.snap_end
                and a_o < R.snap_end and svo[-1] - b_o < R.snap_end
                and joinable(ends_state[n][0], ends_state[other][1])
                and joinable(ends_state[n][1], ends_state[other][0]))

    # the longest pairings take their carriageways first; a later one keeps only what is left
    claimed = [np.zeros(len(S[0]), bool) for S in samp]
    stretches = []
    for n, k, m, other in sorted(cands, key=lambda c: -(samp[c[0]][2][c[2]] - samp[c[0]][2][c[1]])):
        free = [not claimed[n][t] and not claimed[other][partner[n][t] - first[other]] for t in range(k, m + 1)]
        bk, bm, t = None, None, 0
        while t < len(free):
            if not free[t]:
                t += 1
                continue
            u = t
            while u + 1 < len(free) and free[u + 1]:
                u += 1
            if bk is None or u - t > bm - bk:
                bk, bm = t, u
            t = u + 1
        if bk is None:
            continue
        k2, m2 = k + bk, k + bm
        # what is left of a pairing that met a longer one carries on from it, if it is long
        # enough for a piece of road of its own
        sv = samp[n][2]
        if not (accept(n, k2, m2, other) or ((k2, m2) != (k, m) and sv[m2] - sv[k2] >= R.min_whole
                                             and accept(n, k, m, other))):
            continue
        po = [int(partner[n][t]) - first[other] for t in range(k2, m2 + 1)]
        claimed[n][k2:m2 + 1] = True
        claimed[other][min(po):max(po) + 1] = True
        stretches.append((n, k2, m2, other))

    def way_at(n, s):
        for i, a, b in spans[n]:
            if a - 1e-6 <= s <= b + 1e-6:
                return i
        return spans[n][-1][0]

    def ring_point(r, p):
        R = ring_pts[r]
        return tuple(R[int(np.argmin(np.hypot(*(R - p).T)))])

    # the middle line of each stretch, and how far along each carriageway it runs
    S_ = []
    for n, k, m, other in stretches:
        Q, _, sv = samp[n]
        pk = [int(partner[n][t]) for t in range(k, m + 1)]
        mid = np.array([(Q[t] + allQ[p]) / 2 for t, p in zip(range(k, m + 1), pk)])
        if len(mid) > 4:
            sm = gaussian_filter1d(mid, 1.5, axis=0, mode="nearest")
            sm[0], sm[-1] = mid[0], mid[-1]
            mid = sm
        # bridge, tunnel and layer along the middle line, from either carriageway
        fl = []
        for t, p in zip(range(k, m + 1), pk):
            wn, wo = ways[allW[first[n] + t]], ways[allW[p]]
            br, tu = wn["bridge"] or wo["bridge"], wn["tunnel"] or wo["tunnel"]
            lay = wn.get("layer", 0) if (wn["bridge"] or wn["tunnel"]) else (
                wo.get("layer", 0) if (wo["bridge"] or wo["tunnel"]) else 0)
            # through a signalised junction of a divided highway: the wide piece
            sg = wn.get("sig") is not None and wn.get("sig") == wo.get("sig")
            fl.append((br, tu, lay, sg))
        svo = samp[other][2]
        Lo, Ln = svo[-1], sv[-1]
        a_n, b_n = sv[k], sv[m]
        a_o, b_o = sorted((svo[pk[0] - first[other]], svo[pk[-1] - first[other]]))
        # run on into an ordinary junction at either end, when both carriageways end there
        head = tail = None
        e0, e1 = ends_state[n][0], ends_state[other][1]
        if a_n < R.snap_end and Lo - b_o < R.snap_end and joinable(e0, e1):
            q = (cpts[n][0] + cpts[other][-1]) / 2
            if e0[0] == "ring":
                q = ring_point(e0[1], q)
            mid = np.vstack([q, mid])
            fl = [fl[0]] + fl
            a_n, b_o, head = 0.0, Lo, e0[0]
        e0, e1 = ends_state[n][1], ends_state[other][0]
        if Ln - b_n < R.snap_end and a_o < R.snap_end and joinable(e0, e1):
            q = (cpts[n][-1] + cpts[other][0]) / 2
            if e0[0] == "ring":
                q = ring_point(e0[1], q)
            mid = np.vstack([mid, q])
            fl = fl + [fl[-1]]
            b_n, a_o, tail = Ln, 0.0, e0[0]
        # drop points that nearly repeat the one before (an end that snapped onto its neighbour)
        keep = [0] + [t for t in range(1, len(mid) - 1) if np.hypot(*(mid[t] - mid[t - 1])) >= 1.0
                      and np.hypot(*(mid[t] - mid[-1])) >= 1.0] + [len(mid) - 1]
        mid, fl = mid[keep], [fl[t] for t in keep]
        S_.append(dict(n=n, other=other, a_n=a_n, b_n=b_n, a_o=a_o, b_o=b_o, mid=mid, fl=fl,
                       head=head, tail=tail))

    # two stretches that follow each other along a carriageway, with next to nothing between
    # them, meet at one point
    along = {}
    for s in S_:
        along.setdefault(s["n"], []).append((s["a_n"], s["b_n"], s, "n"))
        along.setdefault(s["other"], []).append((s["a_o"], s["b_o"], s, "o"))
    for c, lst in along.items():
        lst.sort(key=lambda u: u[0])
        for (a1, b1, s1, r1), (a2, b2, s2, r2) in zip(lst[:-1], lst[1:]):
            if a2 - b1 > JOIN_GAP or a2 < b1 - 1e-6:
                continue
            e1 = -1 if r1 == "n" else 0          # the end of s1's middle line at b1
            e2 = 0 if r2 == "n" else -1          # the end of s2's middle line at a2
            q = (s1["mid"][e1] + s2["mid"][e2]) / 2
            s1["mid"][e1] = q
            s2["mid"][e2] = q
            if r1 == "n":
                s1["b_n"] = a2
            else:
                s1["b_o"] = a2

    new_ways, mids, joins, mlev = [], [], [], []
    cut = {}                 # way index -> [(s from, s to, entry point, exit point)] in the way's own s
    for s in S_:
        n, other, mid, fl = s["n"], s["other"], s["mid"], s["fl"]
        a_n, b_n, a_o, b_o = s["a_n"], s["b_n"], s["a_o"], s["b_o"]
        wi = ways[way_at(n, a_n)]
        # each carriageway's usual lanes along the stretch, not those at a junction approach
        lanes = _usual_lanes(ways, spans[n], a_n, b_n, R.lanes_of) + _usual_lanes(ways, spans[other], a_o, b_o, R.lanes_of)
        kind = R.two_way_kind(lanes)
        # at the map edge the merged road keeps the carriageways' clipped ends
        c0 = bool(s["head"]) and (ways[chains[n][0]]["clip_start"] or ways[chains[other][-1]]["clip_end"])
        c1 = bool(s["tail"]) and (ways[chains[n][-1]]["clip_end"] or ways[chains[other][0]]["clip_start"])
        # one piece for each run of the same bridge and tunnel flags
        flag = lambda f: (f[0], f[1], f[3])
        cuts = [0] + [t for t in range(1, len(fl)) if flag(fl[t]) != flag(fl[t - 1])] + [len(fl) - 1]
        pieces = []
        for u, (t0, t1) in enumerate(zip(cuts[:-1], cuts[1:])):
            if t1 <= t0:
                continue
            br, tu, lay, sg = fl[t0]
            pieces.append(_piece(wi, mid[t0:t1 + 1], kind=SIGNAL_PIECE if sg else kind, rbt=False, bridge=br,
                                 tunnel=tu, layer=lay, clip_start=c0 and t0 == 0, clip_end=c1 and t1 == len(fl) - 1))
        if not pieces:
            pieces = [_piece(wi, mid, kind=SIGNAL_PIECE if fl[0][3] else kind, rbt=False, clip_start=c0,
                             clip_end=c1)]
        for p in pieces:
            p.pop("orig_kind", None)
            p.pop("sig", None)
        new_ways.append(pieces)
        mids.append(mid)
        mlev.append([(f[0], f[1]) for f in fl] if len(fl) == len(mid) else [(False, False)] * len(mid))
        joins.append((s["head"] == "open", s["tail"] == "open"))
        # this chain runs along the middle line; the other chain runs against it
        for c, a, b, m0, m1 in ((n, a_n, b_n, mid[0], mid[-1]), (other, a_o, b_o, mid[-1], mid[0])):
            for i, s0, s1 in spans[c]:
                if b < s0 or a > s1:
                    continue
                cut.setdefault(i, []).append((max(a, s0) - s0, min(b, s1) - s0,
                                              tuple(m0) if a >= s0 else None, tuple(m1) if b <= s1 else None))

    uses = {}
    for w in ways:
        for p in {key(p) for p in w["pts"]}:
            uses[p] = uses.get(p, 0) + 1
    out, merged_keys = [], set()
    absorbed = {}            # a carriageway end swallowed by a merged stretch -> its point on the middle line
    for i, w in enumerate(ways):
        if i not in cut:
            out.append(w)
            continue
        P = np.array(w["pts"], float)
        s = _arclen(P)
        at = lambda v: (float(np.interp(v, s, P[:, 0])), float(np.interp(v, s, P[:, 1])))
        # leave the merged road gradually: points within TAPER of it are dropped, except where
        # another road joins, so the carriageway runs straight from there onto the middle line
        tapered = lambda v, lo, hi: lo < v < hi
        start, last = tuple(P[0]), -1.0
        for a, b, m0, m1 in sorted(cut[i], key=lambda c: c[0]):
            if split is not None:
                # the middle line's end can lie a little beyond the carriageway's own end of the
                # stretch (the two carriageways' ends are paired on a slant): the carriageway
                # leaves from the point beside it, so it doesn't double back
                for m, e in ((m0, 0), (m1, 1)):
                    if m is None:
                        continue
                    d_, k_, q_ = _nearest_on(P, np.array(m, float))
                    if d_ < R.keep:
                        v_ = float(s[k_] + math.hypot(q_[0] - P[k_][0], q_[1] - P[k_][1]))
                        if e == 0:
                            a = max(min(a, v_), last)
                        else:
                            b = max(b, v_)
            for p, v in zip(P, s):
                if a - 1.0 <= v <= b + 1.0:
                    merged_keys.add(key(p))
            if m0 is not None and a <= 1.0 and last < 0:
                absorbed[key(P[0])] = m0
            if start is not None and a - max(last, 0.0) > 1.0 and m0 is not None:
                lo = max(last, 0.0)
                keep = [start] + [tuple(p) for p, v in zip(P, s) if last < v < a and key(p) != key(start)
                                  and (not tapered(v, a - R.taper, a) or uses.get(key(p), 0) > 1)]
                if a - R.taper > lo + 1.0 and not any(a - R.taper <= v < a for p, v in zip(P, s) if uses.get(key(p), 0) > 1):
                    keep.append(at(a - R.taper))
                if last < 0 and float(_arclen(np.array(keep + [m0], float))[-1]) < STUB:
                    absorbed[key(P[0])] = m0       # too short to keep: the end joins the middle line
                else:
                    out.append(_piece(w, keep + [m0], clip_end=False, _cut=True,
                                      clip_start=w["clip_start"] and last < 0))
            start, last = m1, b
        if start is not None and s[-1] - b > 1.0:
            rest = [start]
            if s[-1] - b > R.taper + 1.0 and not any(b < v <= b + R.taper for p, v in zip(P, s) if uses.get(key(p), 0) > 1):
                rest.append(at(b + R.taper))
            rest += [tuple(p) for p, v in zip(P, s) if v > b
                     and (not tapered(v, b, b + R.taper) or uses.get(key(p), 0) > 1 or v == s[-1])]
            if float(_arclen(np.array(rest, float))[-1]) < STUB:
                absorbed[key(P[-1])] = start
            else:
                out.append(_piece(w, rest, clip_start=False, clip_end=w["clip_end"], _cut=True))
        elif start is not None:
            absorbed[key(P[-1])] = start

    # a merged road that ran into a junction where the cross road was merged too joins the
    # cross road's middle line at its nearest point
    if new_ways:
        for n, (head, tail) in enumerate(joins):
            for e, on in ((0, head), (-1, tail)):
                if not on:
                    continue
                best = None
                for o, M in enumerate(mids):
                    if o == n:
                        continue
                    d = np.hypot(*(M - mids[n][e]).T)
                    # only onto a stretch on the same level: at Aotea Quay the slip lanes merged
                    # beside the flyover ran into the junction under it, 1 m from the flyover's
                    # line, and were joined to the bridge 7 m above
                    d = np.where([lv == mlev[n][e] for lv in mlev[o]], d, np.inf)
                    j = int(np.argmin(d))
                    if d[j] < R.snap_end and (best is None or d[j] < best[0]):
                        best = (float(d[j]), o, j)
                if best:
                    old = key(mids[n][e])
                    mids[n][e] = mids[best[1]][best[2]]
                    q = tuple(map(float, mids[n][e]))
                    new_ways[n][e]["pts"][e] = q
                    for k_, v_ in absorbed.items():
                        if key(v_) == old:
                            absorbed[k_] = q

    # roads that met a merged carriageway move onto the middle line: each run of their points
    # that lay on the carriageways becomes one point, the nearest sample of the middle line
    # (or the middle line's end, for a carriageway end the merged road swallowed)
    if new_ways:
        mtree = cKDTree(np.concatenate(mids))
        flat = [tuple(map(float, q)) for mid in mids for q in mid]
        final, moved = [], {}
        for w in out:
            P = list(w["pts"])
            if w.get("rbt") or not any(key(p) in merged_keys or key(p) in absorbed for p in P):
                final.append(w)
                continue
            Q, k = [], 0
            while k < len(P):
                if key(P[k]) not in merged_keys and key(P[k]) not in absorbed:
                    Q.append(P[k]); k += 1
                    continue
                m = k
                while m + 1 < len(P) and (key(P[m + 1]) in merged_keys or key(P[m + 1]) in absorbed):
                    m += 1
                hit = [absorbed[key(p)] for p in P[k:m + 1] if key(p) in absorbed]
                if hit:
                    Q.append(tuple(map(float, hit[0])))
                else:
                    c = np.mean(np.array(P[k:m + 1], float), axis=0)
                    Q.append(flat[int(mtree.query(c)[1])])
                k = m + 1
            # a road that comes back to the same junction point a little way on (a cross road
            # whose two meeting points with the carriageways both moved there) loses the loop;
            # roads that met it inside the loop move to the junction too
            k = 0
            while k < len(Q):
                for m in range(min(len(Q) - 1, k + 6), k, -1):
                    if key(Q[m]) == key(Q[k]):
                        for q in Q[k + 1:m]:
                            moved[key(q)] = Q[k]
                        Q = Q[:k + 1] + Q[m + 1:]
                        break
                k += 1
            Q = [q for n_, q in enumerate(Q) if n_ == 0 or key(q) != key(Q[n_ - 1])]
            if len(Q) < 2 or (len(Q) <= 3 and math.hypot(Q[0][0] - Q[-1][0], Q[0][1] - Q[-1][1]) < 3.0):
                continue                       # nothing left, or a piece between the carriageways
            w["pts"] = Q
            w["_cut"] = True
            final.append(w)
        if moved:
            for w in final:
                P = w["pts"]
                for e in (0, -1):
                    if key(P[e]) in moved:
                        P[e] = moved[key(P[e])]
            final = [w for w in final if len(w["pts"]) > 2 or key(w["pts"][0]) != key(w["pts"][-1])]
        out = final
    out += [p for pieces in new_ways for p in pieces]
    out, twins = _twins(out, R)
    for w in out:
        w.pop("_cut", None)
    out = _restore(out)
    km = sum(float(_arclen(m)[-1]) for m in mids) / 1000
    print(f"  {R.label}: {len(new_ways)} stretches where the carriageways run close together "
          f"merged into one two-way road, {km:.1f} km, from {len(chains)} carriageway chains; "
          f"{twins} leftover piece(s) doubling another tidied away")
    return out


def _twins(ways, R):
    """Tidy what the merging left between the same two points:
    - two pieces of carriageway, one each way, become one two-way piece, or one point when they
      are very short;
    - a piece of carriageway beside a two-way road between the same points, or points within
      BESIDE of them, goes, since the road already carries its traffic; its ends join the
      road's;
    - short pieces that only go out to a point and back, with nothing else at that point (a
      cross street between the carriageways, drawn as two ways), go."""
    by, touch = {}, {}
    for i, w in enumerate(ways):
        for p in {key(p) for p in w["pts"]}:
            touch[p] = touch.get(p, 0) + 1
        if not w.get("rbt") and len(w["pts"]) >= 2:
            a, b = key(w["pts"][0]), key(w["pts"][-1])
            if a != b:
                by.setdefault((min(a, b), max(a, b)), []).append(i)
    length = lambda w: float(_arclen(np.array(w["pts"], float))[-1])
    # with rules that split merged roads at ramps (merge_close), a piece of carriageway that a
    # ramp or one-way road meets part way along stays as it is: on a two-way piece that road
    # would meet both directions at one node
    split = getattr(R, "split", None)
    held = set()
    if split is not None:
        at_pt = {}
        for i, w in enumerate(ways):
            for p in w["pts"]:
                at_pt.setdefault(key(p), set()).add(i)
        for i, w in enumerate(ways):
            if R.cand(w) and any(split(ways[j]) for p in w["pts"][1:-1] for j in at_pt[key(p)] if j != i):
                held.add(i)
    drop, remap, made = set(), {}, []
    for (a, b), idx in by.items():
        if len(idx) < 2 or not any(ways[i].get("_cut") for i in idx):
            continue
        if (any(touch[e] == len(idx) for e in (a, b)) and all(length(ways[i]) < R.keep for i in idx)
                and not held & set(idx)):
            drop |= set(idx)
            continue
        one = [i for i in idx if R.cand(ways[i]) and i not in held]
        fw = [i for i in one if key(ways[i]["pts"][0]) == a and i not in drop]
        bw = [i for i in one if key(ways[i]["pts"][0]) == b and i not in drop]
        pair = next(((i, j) for i in fw for j in bw if ways[i].get("_cut") or ways[j].get("_cut")), None)
        if pair is None:
            continue
        i, j = pair
        wi, wj = ways[i], ways[j]
        drop |= {i, j}
        L = float(_arclen(np.array(wi["pts"], float))[-1])
        if L < TWIN_SHORT:
            remap[b] = wi["pts"][0]
            continue
        # the straighter of the two, as a two-way road with both carriageways' lanes
        Lj = float(_arclen(np.array(wj["pts"], float))[-1])
        base = wi if L <= Lj else _piece(wj, wj["pts"][::-1], clip_start=wj["clip_end"], clip_end=wj["clip_start"])
        lanes = R.lanes_of(wi) + R.lanes_of(wj)
        made.append(_piece(base, base["pts"], kind=R.two_way_kind(lanes), rbt=False,
                           bridge=wi["bridge"] or wj["bridge"], tunnel=wi["tunnel"] and wj["tunnel"]))
    # a leftover piece of carriageway running beside a two-way road from (nearly) the same point
    # to (nearly) the same point
    two = [j for j, w in enumerate(ways) if w["kind"] in R.two_way and not w.get("rbt")
           and j not in drop and len(w["pts"]) >= 2]
    if two:
        E = np.array([[*ways[j]["pts"][0], *ways[j]["pts"][-1]] for j in two], float)
        for i, w in enumerate(ways):
            if i in drop or i in held or not w.get("_cut") or not R.cand(w) or w.get("rbt") or len(w["pts"]) < 2:
                continue
            A, B = np.array(w["pts"][0], float), np.array(w["pts"][-1], float)
            for j, (x0, z0, x1, z1) in zip(two, E):
                for P0, P1 in (((x0, z0), (x1, z1)), ((x1, z1), (x0, z0))):
                    if (np.hypot(*(A - P0)) <= BESIDE and np.hypot(*(B - P1)) <= BESIDE
                            and abs(length(w) - length(ways[j])) < 0.3 * length(ways[j])
                            and np.hypot(*(np.array(w["pts"][len(w["pts"]) // 2]) - np.mean(ways[j]["pts"], axis=0)))
                            < R.gap + length(ways[j]) / 2):
                        drop.add(i)
                        for e, P in ((key(w["pts"][0]), P0), (key(w["pts"][-1]), P1)):
                            if e != key(P):
                                remap[e] = tuple(map(float, P))
                        break
                if i in drop:
                    break
    if not drop:
        return ways, 0
    out = [w for i, w in enumerate(ways) if i not in drop] + made
    if remap:
        for w in out:
            P = [remap.get(key(p), p) for p in w["pts"]]
            w["pts"] = [p for n_, p in enumerate(P) if n_ == 0 or key(p) != key(P[n_ - 1])]
        out = [w for w in out if len(w["pts"]) >= 2]
    return out, len(drop)
