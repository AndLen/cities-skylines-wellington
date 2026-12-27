"""Shape shallow merges so the game can build them.

Where a ramp leaves or joins a motorway, OpenStreetMap draws the two lines meeting at a point
and running side by side for a long way, a few degrees apart. separate.py lets them stay close
over its TAPER, so the junction sits where the two lines are almost parallel. The game cuts
each piece back at a junction until its edges clear the other pieces (NetSegment.CalculateCorner,
see review/game_rules/junctions.md), and at 5 to 10 degrees that cut is 70 to 200 m: the ramp's
first piece is swallowed whole and the motorway is left with a long black wedge.

shape() moves each such junction along the motorway to where the ramp is far enough out to
leave at ANGLE degrees: it finds the first point P on the ramp whose distance from the motorway
lets a straight piece at ANGLE reach it from the motorway with room for the game's cut, puts a
new junction J on the motorway ANGLE degrees back from P, and runs the ramp from J straight to P,
rounding the bend at P. The ramp beyond P stays where it was. The old meeting point stays on the
motorway as an ordinary point.

It leaves alone anything with a tunnel, bridge, portal role or roundabout on the stretch, any
merge with another junction on either line between the old and new meeting points, and merges
already at ANGLE or more. Map-wide: every junction is looked at the same way.

merge_lanes() does the same before separate.py runs, for a ramp drawn as a lane of the motorway
along the foot of a hillside or the top of a bank: there separate.py would push the ramp off
the motorway and up or down the slope, where the game cuts it into the hill or stands it on a
fill. The SH2 to SH1 ramp at Ngauranga runs within 2 to 13 m of the northbound carriageway for
its last 170 m; pushed 21 m out, it sat in a 12 m cut in the spur at (-624, 3009). It is done
at first only for the ramps listed in LANES. Since 8 December 2026 it is done for every ramp the
test finds with LANE_RISE_ANY: pushed out, the Johnsonville on-ramp (19 m off its slip lane, in
a 9 m cutting), the Ngauranga Gorge slip road and the Thorndon ramp each came out of the check
as a scar, a side cut and a wall at once (review/triage_8dec/B.md).
"""
import math
import os

import numpy as np

import corners
import fillet
import separate as sep

ANGLE = 18.0        # the angle the ramp leaves the motorway at, after shaping
SHALLOW = 12.0      # merges shallower than this over the first CHORD metres are shaped
CHORD = 15.0        # the angle of a leg is measured along this much of it
ROOM = 10.0         # the ramp's first piece is this much longer than the game's cut at ANGLE
REACH = 400.0       # P is looked for within this far along the ramp
ROUND = 60.0        # radius of the bend at P
MOVE = 150.0        # a junction moves along the motorway at most this far
CLEAR = 30.0        # and ends up at least this far from any other junction or way end on it
MAIN = sep.MAINLINE | {"HighwayRamp"}
# merge_lanes: the ramps (OpenStreetMap ways) it may join to the motorway early. One is, when
# the place separate.py would push it to stands LANE_RISE above or below the ground on its real
# line for LANE_RUN along it
LANES = {35448593, 16490095}  # SH2 to SH1 northbound at Ngauranga, under the spur
LANE_RISE = 8.0
LANE_RISE_ANY = float(os.environ.get("NET_LANE_RISE", "5.0"))   # any other ramp, when the ground there
                    # stands this far above or below (0: only the ramps in LANES)
LANE_MOVE_MOST = 220.0  # the meeting point of such a ramp may move this far (MOVE for the rest): the
                    # Johnsonville on-ramp runs as a lane of the motorway for 195 m
LANE_RUN = 20.0
LANE_MOVE = 60.0    # and only when the meeting point moves this far: a shorter stretch beside the
                    # motorway is a merge, which separate.py eases out, and not a lane
LANE_SPREAD = 6.0   # what the motorway's own carriageways move towards the ramp when they spread
LANE_STEP = 5.0
LANE_ROOM = 5.0     # ROOM for these: the Ngauranga ramp's last point before its own next junction
                    # is 55 m out along a piece at ANGLE, 1.4 m short of the cut plus ROOM

key = sep.key


def _len(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


def _arc(pts):
    out = [0.0]
    for a, b in zip(pts[:-1], pts[1:]):
        out.append(out[-1] + _len(a, b))
    return out


def _dir(pts, d=CHORD):
    """Unit direction from pts[0] to the point d along pts."""
    q = sep._at(pts, d)
    L = _len(pts[0], q) or 1.0
    return ((q[0] - pts[0][0]) / L, (q[1] - pts[0][1]) / L)


def _foot(pts, arc, p):
    """(distance from p to the polyline pts, arc length of its foot)."""
    best = (math.inf, 0.0)
    for k, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
        dx, dz = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dz * dz
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
        q = (a[0] + t * dx, a[1] + t * dz)
        d = _len(p, q)
        if d < best[0]:
            best = (d, arc[k] + t * math.sqrt(L2))
    return best


def _plain(w):
    return not (w["tunnel"] or w["bridge"] or w.get("role") or w.get("rbt"))


def shape(ways, angle=ANGLE, shallow=SHALLOW, log=print, trace=(), only=None, room=ROOM, carry=True,
          what="shallow merges shaped", move=MOVE):
    """only(the ramp's way, its points from the old meeting point out to P, the motorway's points
    from it, their half widths, how far the meeting point would move) says whether a merge that
    could be shaped is to be; without it every one is. Without carry, a change of motorway
    piece at the old meeting point stays there instead of moving to the new one."""
    touch = {}
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            touch.setdefault(key(p), []).append((i, k))
    done, used, gone = 0, set(), set()
    why = {}

    def skip(reason):
        why[reason] = why.get(reason, 0) + 1
        if any(math.hypot(pk[0] - x, pk[1] - z) < 40 for x, z in trace):
            log(f"   ({pk[0]:.0f}, {pk[1]:.0f}) {B['kind']}: {reason}")
    for pk, legs_at in list(touch.items()):
        if len(legs_at) not in (2, 3):
            continue
        # legs leaving the point: (way, index, step)
        legs = []
        for i, k in legs_at:
            n = len(ways[i]["pts"])
            if k < n - 1:
                legs.append((i, k, 1))
            if k > 0:
                legs.append((i, k, -1))
        if len(legs) != 3:
            continue
        for b in legs:
            bi, bk, bstep = b
            B = ways[bi]
            if bi in used or B["kind"] != "HighwayRamp" or bk not in (0, len(B["pts"]) - 1) or not _plain(B):
                continue
            through = [g for g in legs if g is not b]
            if any(ways[g[0]]["kind"] not in MAIN or g[0] in used or not _plain(ways[g[0]]) for g in through):
                skip("not a plain motorway or ramp through the point"); continue
            # the two other legs must carry on through the point as one line
            pts_of = lambda g: ways[g[0]]["pts"][g[1]::g[2]] if g[2] == 1 else ways[g[0]]["pts"][g[1]::-1]
            d0, d1 = _dir(pts_of(through[0])), _dir(pts_of(through[1]))
            if d0[0] * d1[0] + d0[1] * d1[1] > -math.cos(math.radians(30)):
                skip("the other two legs turn at the point"); continue
            bp = pts_of(b)
            # the ramp runs on through the points where one OpenStreetMap way of it ends and
            # the next begins (nothing else there): the Johnsonville on-ramp is two ways, and
            # stopped at their join it was "never far enough out"
            chain, joins_at, tip = [(bi, 0)], set(), bi
            while True:
                at = touch[key(bp[-1])]
                if len(at) != 2 or len(bp) > 400:
                    break
                (ni, nk), = [(i, k) for i, k in at if i != tip] or [(None, None)]
                if ni is None or ni in used or ni in [c[0] for c in chain]:
                    break
                nw = ways[ni]
                if nw["kind"] != "HighwayRamp" or not _plain(nw) or nk not in (0, len(nw["pts"]) - 1):
                    break
                joins_at.add(len(bp) - 1)
                chain.append((ni, len(bp) - 1))
                bp = bp + (nw["pts"][1:] if nk == 0 else nw["pts"][-2::-1])
                tip = ni
            db = _dir(bp)
            ang = [math.degrees(math.acos(max(-1.0, min(1.0, db[0] * d[0] + db[1] * d[1])))) for d in (d0, d1)]
            m = 0 if ang[0] <= ang[1] else 1
            if ang[m] >= shallow:
                skip("not shallow"); continue
            mg = through[m]
            mp = pts_of(mg)
            marc = _arc(mp)
            hb, hm = sep.HALF_WIDTH[B["kind"]], sep.HALF_WIDTH[ways[mg[0]]["kind"]]
            need = max(corners.straight_cut(hb, hm, angle), corners.straight_cut(hm, hb, angle)) + room
            # first point P on the ramp far enough out
            barc = _arc(bp)
            hit = None
            for k in range(1, len(bp)):
                if barc[k] > REACH:
                    break
                if len(touch[key(bp[k])]) > 1 and k not in joins_at:
                    break                       # another junction on the ramp first
                d, s = _foot(mp, marc, bp[k])
                if d / math.sin(math.radians(angle)) >= need:
                    hit = (k, d, s)
                    break
            if not hit:
                skip("ramp never far enough out before a junction or REACH"); continue
            k, d, s = hit
            t = s - d / math.tan(math.radians(angle))
            if t <= 5.0 or t >= marc[-1] - 1.0:
                skip("new meeting point off the motorway way, or no move"); continue
            if t > move:
                skip("junction would move too far"); continue
            # nothing else may meet the motorway between the old and new meeting points, nor
            # within CLEAR of the new one, where it would leave a piece too short to build
            if any(len(touch[key(q)]) > 1 for q, a in zip(mp[1:], marc[1:]) if a <= t + CLEAR):
                skip("another junction on the motorway in the way"); continue
            if t + CLEAR > marc[-1] and mg[1] + mg[2] * (len(mp) - 1) in (0, len(ways[mg[0]]["pts"]) - 1):
                skip("too close to the end of the motorway way"); continue
            if only is not None and not only(B, bp[:k + 1], mp, hb, hm, t):
                skip("not asked for"); continue
            J = sep._at(mp, t)
            # put J into the motorway way
            mw = ways[mg[0]]
            mpts = mw["pts"]
            if mg[2] == 1:
                ins_arc = _arc(mpts)[mg[1]] + t
            else:
                ins_arc = _arc(mpts)[mg[1]] - t
            mw["pts"] = sep._insert(mpts, [(ins_arc, J)])
            if not any(_len(J, q) < 0.01 for q in mw["pts"]):
                mw["pts"] = mpts
                skip("could not insert the new meeting point"); continue
            # where two motorway ways meet end to end at the old point (the motorway changes piece
            # there, as at a lane drop), the change moves to the new point with the junction
            other = [g for g in through if g is not mg][0]
            if carry and other[0] != mg[0] and len(touch[pk]) == 3:
                ow = ways[other[0]]
                iJ = min(range(len(mw["pts"])), key=lambda n: _len(J, mw["pts"][n]))
                if mg[2] == 1:
                    near, mw["pts"] = mw["pts"][:iJ + 1], mw["pts"][iJ:]
                    near = near[::-1]               # J to the old point
                else:
                    near, mw["pts"] = mw["pts"][iJ:], mw["pts"][:iJ + 1]
                if other[1] == 0:
                    ow["pts"] = near[:-1] + ow["pts"]
                else:
                    ow["pts"] = ow["pts"] + near[::-1][1:]
                used.add(other[0])
            # the ramp: J, then straight to P, the bend at P rounded, then on as before. Where
            # P is on a later way of the ramp, that way takes the new start and the ways before
            # it go
            P = bp[k]
            ci = max(n for n, (_, k0) in enumerate(chain) if k0 < k or n == 0)
            if k in joins_at and ci + 1 < len(chain):
                ci += 1                         # P is the join itself: the way beyond it starts there
            k_end = chain[ci + 1][1] if ci + 1 < len(chain) else len(bp) - 1
            rest = bp[k + 1:k_end + 1]
            new = [J]
            c = fillet._curve(J, P, rest[0], ROUND) if rest else None
            new += c if c else [P]
            new += rest
            wi = chain[ci][0]
            if ci == 0:
                B["pts"] = new if bstep == 1 else new[::-1]
            else:
                # (the way was walked from the end that met the one before it)
                ways[wi]["pts"] = new if key(ways[wi]["pts"][-1]) == key(bp[k_end]) else new[::-1]
            for cj, _ in chain[:ci]:
                ways[cj]["pts"] = []
                gone.add(cj)
            used.update({c_[0] for c_ in chain} | {mg[0]})
            done += 1
            log(f"   gore at ({J[0]:.0f}, {J[1]:.0f}): {ang[m]:.1f} degrees, junction moved {t:.0f} m")
            break
    log(f"   {what}: {done}" + "".join(f"; {v} {k}" for k, v in sorted(why.items())))
    if gone:
        ways[:] = [w for i, w in enumerate(ways) if i not in gone]
    return ways


def _pushed_onto_slope(frame, bp, mp, hb, hm, rise_min=None):
    """Whether separate.py would push the ramp bp, where it runs beside the motorway mp closer
    than their pieces fit, onto ground LANE_RISE (or rise_min) above or below the ground on its
    real line for LANE_RUN metres or more. Both lines run out from the point where they meet."""
    rise_min = LANE_RISE if rise_min is None else rise_min
    marc, barc = _arc(mp), _arc(bp)
    need = hb + hm + sep.GAP
    run = best = 0.0
    u = None
    for s in np.arange(barc[-1], 0.0, -LANE_STEP):      # from P inwards, so the side is known
        q = sep._at(bp, float(s))
        d, sm = _foot(mp, marc, q)
        if d >= 1.0:
            f = sep._at(mp, sm)
            u = ((q[0] - f[0]) / d, (q[1] - f[1]) / d)
        if u is None or d >= need:
            run = 0.0
            continue
        out = need - d + LANE_SPREAD
        rise = float(frame.ground(q[0] + out * u[0], q[1] + out * u[1])[0] - frame.ground(q[0], q[1])[0])
        run = run + LANE_STEP if abs(rise) >= rise_min else 0.0
        best = max(best, run)
    return best >= LANE_RUN


def merge_lanes(ways, frame, log=print, trace=(), lanes=None):
    """Before separate.py: a ramp of LANES (or lanes) drawn as a lane of the motorway beside a
    slope joins the motorway where it first comes alongside, at ANGLE degrees, instead of being
    pushed out onto the slope. Everything else is left for separate.py as before. Other ramps the
    test finds are named in the log, to be tried one at a time.

    The motorway keeps its piece up to the old meeting point (carry=False). At Ngauranga the
    three-lane Highway begins there; begun at the new meeting point instead, its extra 3 m of
    half width, spread towards the spur with the carriageways, dug two cells of the spur's foot
    5 m deeper in the simulated ground."""
    lanes = LANES if lanes is None else lanes
    others, crossed_ = [], []
    # every way's pieces, to see whether another line crosses a ramp (over or under it)
    S0 = np.array([tuple(a) + tuple(b) for w in ways for a, b in zip(w["pts"][:-1], w["pts"][1:])], float).reshape(-1, 4)

    def crossed(bp):
        """Another line crosses the ramp between the old meeting point and the new one: a
        bridge or an underpass stands there, and its piers, its clearance and the pieces under
        it were fitted to the ramp where it is. Joined early under the Thorndon overbridges
        the ramp gained a pillar, a floating piece and a wall and cleared nothing (-3826, -529)."""
        Q = np.asarray(bp, float)
        lo, hi = Q.min(0), Q.max(0)
        near = S0[(np.maximum(S0[:, 0], S0[:, 2]) >= lo[0]) & (np.minimum(S0[:, 0], S0[:, 2]) <= hi[0])
                  & (np.maximum(S0[:, 1], S0[:, 3]) >= lo[1]) & (np.minimum(S0[:, 1], S0[:, 3]) <= hi[1])]
        for a, b in zip(Q[:-1], Q[1:]):
            r = b - a
            c, d = near[:, :2], near[:, 2:] - near[:, :2]
            den = r[0] * d[:, 1] - r[1] * d[:, 0]
            ok = np.abs(den) > 1e-9
            den = np.where(ok, den, 1.0)
            t = ((c[:, 0] - a[0]) * d[:, 1] - (c[:, 1] - a[1]) * d[:, 0]) / den
            u = ((c[:, 0] - a[0]) * r[1] - (c[:, 1] - a[1]) * r[0]) / den
            # inside both pieces, and not at the ramp's own points (its own ways and the junction)
            hit = ok & (t > 0.0) & (t < 1.0) & (u > 1e-6) & (u < 1 - 1e-6)
            for t_ in t[hit]:
                x = a + t_ * r
                if np.hypot(*(Q - x).T).min() > 0.5:
                    return True
        return False

    def only(B, bp, mp, hb, hm, t):
        if t < LANE_MOVE:
            return False
        if B.get("osm") in lanes:
            return t <= MOVE and _pushed_onto_slope(frame, bp, mp, hb, hm)
        if LANE_RISE_ANY > 0 and _pushed_onto_slope(frame, bp, mp, hb, hm, LANE_RISE_ANY):
            if crossed(bp):
                crossed_.append(f"way {B.get('osm')} at ({bp[0][0]:.0f}, {bp[0][1]:.0f})")
                return False
            return True
        if _pushed_onto_slope(frame, bp, mp, hb, hm, 0.5 * (LANE_RISE_ANY or LANE_RISE)):
            others.append(f"way {B.get('osm')} at ({bp[0][0]:.0f}, {bp[0][1]:.0f})")
        return False
    ways = shape(ways, log=log, trace=trace, only=only, room=LANE_ROOM, carry=False,
                 what="ramps beside a slope joined to the motorway early", move=LANE_MOVE_MOST)
    if crossed_:
        log("   beside a slope but crossed by another line on the way, left for separate.py: " + "; ".join(crossed_))
    if others:
        log("   also beside a lower slope, left for separate.py: " + "; ".join(others))
    return ways
