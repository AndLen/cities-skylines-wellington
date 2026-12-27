"""Lay motorway splits and merges so their lanes run on, side by side, with Node Controller.

Where a motorway parts into two (a three-lane Highway into a Two Lane Highway and a ramp, say) or
two come together, OpenStreetMap draws the lines meeting at a point, and the build has them leave
that point at their own angles. The game draws that as a Y: each piece is cut back until its edges
clear the others, and a wedge of gravel is left in the fork (Petone, shots/petone_nc_compare.png).

A real split keeps every lane where it is: the two lanes on one side carry on as the carriageway
and the third becomes the ramp, side by side, and only then do they part. The game can't start two
pieces anywhere but the junction node's centre, but Node Controller Renewal can slide each piece's
end sideways at the node (its shift) and cut nothing back (offset 0). So align():

  * finds each junction of three motorway or ramp lines where one line (S) meets two (A and B)
    that leave on the same side, the lanes add up (lanes(S) = lanes(A) + lanes(B)), and nothing is a
    bridge, tunnel, portal or roundabout near it;
  * lays each of A and B as one straight piece from the junction J to a point RUN metres on,
    straight ahead of S and as far to the side as its lanes sit in S's (o, from the lanes' outer
    edges as Node Controller's align tool works them out), with a node there; with the end at J
    shifted by o, that piece is drawn running straight on beside the other;
  * then eases each back onto its own line over BLEND metres;
  * and returns the Node Controller settings for the junction: type Custom, every end at offset 0,
    A and B shifted by their o. game.py nodectl apply puts them on the built network.

A merge is the same thing with the traffic the other way. Junctions where the lanes don't add up
(a lane drop, as at the Petone on-ramp: two lanes and a ramp into two lanes) are left as they are
and counted.
"""
import math

import separate as sep

# lanes of each piece and the outer edge of its outermost lane from its centre (m), from the
# game's lanes (game.py nodectl sides)
LANES = {"Highway": 3, "Two Lane Highway": 2, "Four Lane Highway": 4, "HighwayRamp": 1}
EDGE = {"Highway": 6.0, "Two Lane Highway": 4.22, "Four Lane Highway": 8.0, "HighwayRamp": 2.0}
RUN = 40.0          # the two lines run side by side this far from the junction, as one piece each
BLEND = 60.0        # and ease back onto their own lines over this much more
PAIR = 35.0         # the two lines on one side leave within this many degrees of each other
MIN_BLEND = 25.0    # at least this much easing back before a bridge or tunnel on either line
ADDED = 200.0       # widen(): the ramp's own lane runs this far before it narrows away
TAPER = 80.0        # over one piece this long
CHORD = 15.0        # a line's direction from the junction is measured over this much of it

key = sep.key


def _len(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _unit(a, b):
    L = _len(a, b) or 1.0
    return ((b[0] - a[0]) / L, (b[1] - a[1]) / L)


def _plain(w):
    # a bridge may move a few metres sideways (the Petone off-ramp is a bridge 11 m from the
    # junction, built as a ground piece there); a tunnel, portal or roundabout may not
    return not (w["tunnel"] or w.get("role") or w.get("rbt"))


def _touch(ways):
    t = {}
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            t.setdefault(key(p), []).append((i, k))
    return t


def _walk(ways, touch, i, k, step, far):
    """The points along a line from point k of way i in direction step, following on into the
    next way where one way ends and another begins, out to arc length far: a list of
    (way, index, arc). None if the line meets another junction or ends first."""
    out, s = [(i, k, 0.0)], 0.0
    prev = ways[i]["pts"][k]
    while True:
        pts = ways[i]["pts"]
        k += step
        if k < 0 or k >= len(pts):
            # carry on into the one other way ending here
            p = pts[k - step]
            nxt = [(j, m) for j, m in touch[key(p)] if j != i]
            if len(nxt) != 1:
                return None
            j, m = nxt[0]
            if m not in (0, len(ways[j]["pts"]) - 1):
                return None
            i, step = j, (1 if m == 0 else -1)
            k = m
            continue
        p = pts[k]
        s += _len(prev, p)
        prev = p
        if 0 < k < len(pts) - 1 and len(touch[key(p)]) > 1:
            return None                     # another line joins here
        if s > 0:
            out.append((i, k, s))
        if s >= far:
            return out


def _dir(ways, path):
    """Unit direction along a walked path, over its first CHORD metres."""
    i0, k0, _ = path[0]
    p0 = ways[i0]["pts"][k0]
    for i, k, s in path:
        if s >= CHORD:
            return _unit(p0, ways[i]["pts"][k])
    i, k, _ = path[-1]
    return _unit(p0, ways[i]["pts"][k])


def _smooth(x):
    x = max(0.0, min(1.0, x))
    return x * x * (3 - 2 * x)


def _node_at(ways, path, arc, P, start, new_ways):
    """Put point P into the line walked as path, just before its first point at or past arc, and
    split that way there so P is a node. start is where the walk began."""
    prev = None
    for i, k, s in path:
        if s >= arc:
            break
        prev = (i, k)
    if prev is not None and prev[0] == i:
        step = 1 if k > prev[1] else -1
    else:
        # the walk has just come into way i from its first or last point, which is where the
        # line it came along ends
        came = ways[prev[0]]["pts"][prev[1]] if prev is not None else start
        at0 = _len(ways[i]["pts"][0], came) < 0.01 or k == 1 and _len(ways[i]["pts"][-1], came) >= 0.01
        step = 1 if at0 else -1
    ins = k if step == 1 else k + 1
    w = ways[i]
    pts = list(w["pts"])
    pts.insert(ins, P)
    if 0 < ins < len(pts) - 1:
        first, second = dict(w), dict(w)
        first["pts"], second["pts"] = pts[:ins + 1], pts[ins:]
        ways[i] = first
        new_ways.append(second)
    else:
        w["pts"] = pts


def _interp(ways, path, arc):
    """The point at arc along a walked path."""
    last = None
    for i, k, s in path:
        p = ways[i]["pts"][k]
        if s >= arc:
            if last is None:
                return (float(p[0]), float(p[1]))
            q, sq = last
            f = (arc - sq) / ((s - sq) or 1.0)
            return (float(q[0]) + f * (float(p[0]) - float(q[0])), float(q[1]) + f * (float(p[1]) - float(q[1])))
        last = (p, s)
    i, k, _ = path[-1]
    return tuple(float(v) for v in ways[i]["pts"][k])


def _pair(dirs):
    for a in range(3):
        for b in range(a + 1, 3):
            c = 3 - a - b
            dot = dirs[a][0] * dirs[b][0] + dirs[a][1] * dirs[b][1]
            m = (dirs[a][0] + dirs[b][0], dirs[a][1] + dirs[b][1])
            ml = math.hypot(*m) or 1.0
            back = (dirs[c][0] * m[0] + dirs[c][1] * m[1]) / ml
            if dot >= math.cos(math.radians(PAIR)) and back <= -math.cos(math.radians(PAIR)):
                return (a, b, c)
    return None


def _legs(ways, at):
    legs = []
    for i, k in at:
        n_ = len(ways[i]["pts"])
        if k < n_ - 1:
            legs.append((i, k, 1))
        if k > 0:
            legs.append((i, k, -1))
    return legs


def widen(ways, added=ADDED, taper=TAPER, log=print, near=None):
    """On-ramps and off-ramps where the lanes don't add up (two lanes and a ramp into two lanes):
    the carriageway gets a lane of its own for the ramp, as real motorways have. From the junction
    it is the next wider piece (a Highway for a Two Lane Highway) for ADDED metres, laid towards
    the ramp's side by the extra lane's width so the through lanes run straight on; then one
    piece of TAPER metres brings it back to the carriageway's own line, its end at the wider
    piece stretched by Node Controller to the wider piece's width (a Bend node: its Stretch type ignores the stretch), so the extra
    lane narrows away along it and the through side stays straight. align() then lays the
    junction itself, whose lanes now add up. Returns (ways, settings) for the taper nodes."""
    settings, done, why = [], set(), {}
    while True:
        touch = _touch(ways)
        job = None
        for pk, at in touch.items():
            if pk in done or (near is not None and not any(_len(pk, q) < 50 for q in near)):
                continue
            legs = _legs(ways, at)
            if len(legs) != 3 or any(ways[i]["kind"] not in LANES for i, _, _ in legs):
                continue
            short = [_walk(ways, touch, i, k, st, CHORD) for i, k, st in legs]
            if any(p is None for p in short):
                continue
            pr = _pair([_dir(ways, p) for p in short])
            if pr is None:
                continue
            a, b, c = pr
            kS, kA, kB = (ways[legs[x][0]]["kind"] for x in (c, a, b))
            if LANES[kA] + LANES[kB] != LANES[kS] + 1 or "HighwayRamp" not in (kA, kB) or kS not in (kA, kB):
                continue
            W = next((k_ for k_, n_ in LANES.items() if n_ == LANES[kS] + 1 and k_ != "HighwayRamp"), None)
            if W is None:
                why["no wider piece"] = why.get("no wider piece", 0) + 1
                done.add(pk)
                continue
            ok_ad = None
            for ad in (added, added * 0.75, added * 0.5):
                sp = _walk(ways, touch, *legs[c], ad + taper)
                if sp is not None and all(_plain(ways[i]) for i, _, _ in sp):
                    ok_ad = ad
                    break
            if ok_ad is None:
                why["no room for the extra lane"] = why.get("no room for the extra lane", 0) + 1
                done.add(pk)
                continue
            job = (pk, legs, (a, b, c), W, ok_ad)
            break
        if job is None:
            break
        pk, legs, (a, b, c), W, ad = job
        done.add(pk)
        main, ramp = (a, b) if ways[legs[a][0]]["kind"] != "HighwayRamp" else (b, a)
        kS = ways[legs[c][0]]["kind"]
        J = tuple(float(v) for v in ways[legs[c][0]]["pts"][legs[c][1]])
        spath = _walk(ways, touch, *legs[c], ad + taper)
        e = _dir(ways, spath)                                  # along S, away from the junction
        d = (-e[0], -e[1])
        n = (-d[1], d[0])
        mdir = _dir(ways, _walk(ways, touch, *legs[main], CHORD))
        rdir = _dir(ways, _walk(ways, touch, *legs[ramp], CHORD))
        cross = lambda v: d[0] * v[1] - d[1] * v[0]
        o = (EDGE[W] - EDGE[kS]) * (1 if cross(mdir) >= cross(rdir) else -1)
        D0, T0 = _interp(ways, spath, ad), _interp(ways, spath, ad + taper)
        D = (D0[0] - o * n[0], D0[1] - o * n[1])
        # move the junction and the wider stretch towards the ramp, and ease back along the taper
        moves = [(J, (J[0] - o * n[0], J[1] - o * n[1]))]
        for i, k, s in spath:
            if s <= 0:
                continue
            p = ways[i]["pts"][k]
            f = 1.0 if s <= ad else max(0.0, 1.0 - (s - ad) / taper)
            moves.append((p, (float(p[0]) - o * f * n[0], float(p[1]) - o * f * n[1])))
        for p, q in moves:
            for j, m in touch.get(key(p), []):
                ways[j]["pts"][m] = q
        Jn = moves[0][1]
        done.add(key(Jn))
        # find the S leg again at the moved junction
        def sleg():
            t_ = _touch(ways)
            best = None
            for lg in _legs(ways, t_[key(Jn)]):
                w_ = _walk(ways, t_, *lg, CHORD)
                if w_ is None:
                    continue
                v = _dir(ways, w_)
                dot = v[0] * e[0] + v[1] * e[1]
                if best is None or dot > best[0]:
                    best = (dot, lg)
            if best is not None and best[0] > 0.9:
                return t_, best[1]
            raise RuntimeError("lost the carriageway at the junction")
        # nodes at the taper's two ends, the far one first
        new_ways = []
        t_, lg = sleg()
        _node_at(ways, _walk(ways, t_, *lg, ad + taper), ad + taper, T0, Jn, new_ways)
        ways.extend(new_ways)
        new_ways = []
        t_, lg = sleg()
        _node_at(ways, _walk(ways, t_, *lg, ad + taper), ad, D, Jn, new_ways)
        ways.extend(new_ways)
        # the stretch from the junction to D is the wider piece
        t_, lg = sleg()
        for i, k, s in _walk(ways, t_, *lg, ad + taper):
            if 0 < s < ad - 0.01:
                ways[i]["kind"] = W
        settings.append({"at": [round(D[0], 2), round(D[1], 2)], "type": "Bend",
                         "ends": [{"kind": kS, "dir": [round(_unit(D, T0)[0], 4), round(_unit(D, T0)[1], 4)],
                                   "stretch": round(EDGE[W] / EDGE[kS], 3)},
                                  {"kind": W, "dir": [round(_unit(D, Jn)[0], 4), round(_unit(D, Jn)[1], 4)]}]})
        log(f"   lane added at ({J[0]:.0f}, {J[1]:.0f}): {kS} widened to {W} for {ad:.0f} m, "
            f"tapering back at ({D[0]:.0f}, {D[1]:.0f})")
    log(f"   ramps given a lane of their own: {len(settings)}" + "".join(f"; {v} {k}" for k, v in sorted(why.items())))
    return ways, settings


def _candidates(ways, touch, run, blend):
    found, why = [], {}

    def skip(r):
        why[r] = why.get(r, 0) + 1
    for pk, at in touch.items():
        legs = []
        for i, k in at:
            n = len(ways[i]["pts"])
            if k < n - 1:
                legs.append((i, k, 1))
            if k > 0:
                legs.append((i, k, -1))
        if len(legs) != 3:
            continue
        if any(ways[i]["kind"] not in LANES for i, _, _ in legs):
            continue
        paths = [_walk(ways, touch, i, k, st, run + blend) for i, k, st in legs]
        if any(p is None for p in paths):
            skip("another junction or an end within RUN + BLEND"); continue
        # how far each line runs plain (no bridge, tunnel, portal or roundabout): the straight
        # piece needs RUN plus MIN_BLEND, and the easing back stops short of the rest
        plain = [next((s for i, _, s in p if not _plain(ways[i])), math.inf) for p in paths]
        if not _plain(ways[legs[0][0]]) or min(plain) < run + MIN_BLEND:
            skip("a bridge, tunnel, portal or roundabout near it"); continue
        dirs = [_dir(ways, p) for p in paths]
        pair = None
        for a in range(3):
            for b in range(a + 1, 3):
                c = 3 - a - b
                dot = dirs[a][0] * dirs[b][0] + dirs[a][1] * dirs[b][1]
                m = (dirs[a][0] + dirs[b][0], dirs[a][1] + dirs[b][1])
                ml = math.hypot(*m) or 1.0
                back = (dirs[c][0] * m[0] + dirs[c][1] * m[1]) / ml
                if dot >= math.cos(math.radians(PAIR)) and back <= -math.cos(math.radians(PAIR)):
                    pair = (a, b, c)
        if pair is None:
            skip("not one line meeting two on the same side"); continue
        a, b, c = pair
        kS, kA, kB = (ways[legs[x][0]]["kind"] for x in (c, a, b))
        if LANES[kS] != LANES[kA] + LANES[kB]:
            skip(f"lanes don't add up ({LANES[kS]} into {LANES[kA]} and {LANES[kB]})"); continue
        found.append((pk, legs, paths, dirs, pair, plain))
    return found, why


def align(ways, run=RUN, blend=BLEND, log=print, near=None):
    """Lay out the splits and merges (see the module's note). near: only junctions within 50 m of
    one of these (x, z) points, for trying a place at a time. Returns (ways, settings), settings a
    list of the Node Controller settings for each junction laid out."""
    settings, done = [], set()
    why = {}
    while True:
        touch = _touch(ways)
        found, w_ = _candidates(ways, touch, run, blend)
        if not why:
            why = w_
        found = [f for f in found if f[0] not in done
                 and (near is None or any(_len(f[0], q) < 50 for q in near))]
        if not found:
            break
        pk, legs, paths, dirs, (a, b, c), plain = found[0]
        done.add(pk)
        J = ways[legs[c][0]]["pts"][legs[c][1]]
        J = (float(J[0]), float(J[1]))
        d = (-dirs[c][0], -dirs[c][1])
        n = (-d[1], d[0])                                     # to the left of d
        kS = ways[legs[c][0]]["kind"]
        cross = lambda v: d[0] * v[1] - d[1] * v[0]
        left, right = (a, b) if cross(dirs[a]) >= cross(dirs[b]) else (b, a)
        off = {left: EDGE[kS] - EDGE[ways[legs[left][0]]["kind"]],
               right: -(EDGE[kS] - EDGE[ways[legs[right][0]]["kind"]])}
        ends = [{"kind": kS, "dir": [round(dirs[c][0], 4), round(dirs[c][1], 4)], "shift": 0.0}]
        new_ways = []
        for x in (left, right):
            o = off[x]
            bl = min(blend, plain[x] - run - 5.0)
            P1 = (J[0] + run * d[0] + o * n[0], J[1] + run * d[1] + o * n[1])
            split_at = None
            for i, k, s in paths[x]:
                if s <= 0 or s > run + bl:
                    continue
                p = ways[i]["pts"][k]
                if s <= run:
                    f = s / run
                    q = (J[0] + s * d[0] + o * f * n[0], J[1] + s * d[1] + o * f * n[1])
                else:
                    line = (J[0] + s * d[0] + o * n[0], J[1] + s * d[1] + o * n[1])
                    t = _smooth((s - run) / bl)
                    q = ((1 - t) * line[0] + t * float(p[0]), (1 - t) * line[1] + t * float(p[1]))
                # every way's copy of the point moves (one way ends where the next begins)
                for j, m in touch.get(key(p), [(i, k)]):
                    ways[j]["pts"][m] = q
            _node_at(ways, paths[x], run, P1, J, new_ways)
            ends.append({"kind": ways[legs[x][0]]["kind"], "dir": [round(_unit(J, P1)[0], 4), round(_unit(J, P1)[1], 4)],
                         "shift": round(o, 3)})
        ways.extend(new_ways)
        settings.append({"at": [round(J[0], 2), round(J[1], 2)], "ends": ends})
        log(f"   lanes aligned at ({J[0]:.0f}, {J[1]:.0f}): {kS} with "
            + " and ".join(f"{e['kind']} shifted {e['shift']:+.2f}" for e in ends[1:]))
    log(f"   splits and merges laid lane by lane: {len(settings)}"
        + "".join(f"; {v} {k}" for k, v in sorted(why.items())))
    return ways, settings
