r"""A station throat: a ladder of turnouts that joins every platform track of a terminus to the line.

Wellington is "End of the line Trainstation", with six platform tracks 16 m apart, but the built
line into it is a single track. Without a throat only one platform can be joined (the station
command's joins=one) and the other five are dead. This works out a throat offline, checks it by
the game's own rules, and gives the station command the pieces to lay (joins=throat).

    python -I scripts/throat.py                 the Wellington throat from the plan, with checks
    python -I scripts/throat.py --aerial        and draw it over the aerial photo, with the real
                                                yard from OpenStreetMap, into shots/wellington_throat.jpg

make_stations.py calls design_best() for every terminus whose joins=one leaves platform tracks
unjoined, so the plan and its preview carry the throat; running this file on its own only reports
and draws.

The shape, in the station's own frame (s out along the platforms from their open ends, l across):

    platform ends   E0 E1 E2 E3 E4 E5        (l = -40, -24, -8, 8, 24, 40)
                     |  |  |  |  |  |
                     |  |  |  J4-/  |        a branch straight along the platform's own line
                     |  |  |  | /\--J5       from its turnout J to its open end
                     |  |  J2 |/             each leg a straight ladder at angle theta to the
                     |  | /   Q              platforms, from Q out to the outermost track, where
                     |  J1   /               the leg bends onto that track's line (a Bend node)
                     J0/    |
                            |  trunk: straight on from Q along track m's line, then a curve (the
                            |  mod's JoinTrack shape, 0.35 of the length out along each end) to
                            L  the loose end of the line, which the station command leaves once
                               it has taken out the line along the station and its throat

Track m (the trunk's) runs straight through Q; the tracks on each side of it hang off a ladder
leg. Each piece is a game segment given by its two end nodes and the directions there, the way
the mod's build lines and Move It give them, and the game draws its curve from those
(NetSegment.CalculateMiddlePoints).

The checks, from the game's code and review/game_rules:
  - every turn a train makes at a node is under 35 degrees (Train Track's m_maxTurnAngle is 45, and
    PathFind tests the two directions at a node against 0.01 - cos 45, so a train will not take a
    turn of much over 45 degrees);
  - every piece keeps at least 6 m of its own mesh once the game's corner rule has cut both of its
    ends (scripts/corners.py; Train Track's m_minCornerOffset is 12 m, and a turnout at angle
    theta cuts the inner edge back about (5 + 5 cos theta) / sin theta + 2 m), so no piece is
    swallowed by its junctions;
  - no two pieces overlap: pieces that don't share a node stay two half widths (10 m) apart,
    centre to centre, and pieces that do share one stay 9 m apart beyond their cuts there; and
    no other rail is within 10 m and no built road within 13 m of the throat;
  - the trunk curve is no tighter than the station's join limit (make_stations.radius_limit) and
    no piece climbs more than the station plan's --max-grade (over 4 % is warned about);
  - no node is over the sea, and the dig and fill under the throat are reported.

The station's track (Train Station Track) is taken as 5 m half width with no minimum corner
offset; its real values are not in shots/netinfo.json.
"""
import argparse
import json
import math
import os
import re
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import corners
import shrink_shots

HW = 5.0                  # Train Track half width
CLEAR = 2 * HW            # centre to centre between pieces that do not share a node
CLEAR_SHARED = 9.0        # beyond the cuts, for pieces that share a node
MAX_TURN = 35.0           # degrees a train may turn at a node (the game refuses over 45)
MIN_SPAN = 6.0            # metres of a piece's own mesh left after the cuts at both ends: scripts/corners.py
                          # holds a piece to 2 m; 4 m more, since its port matches the game within 1 m
                          # at only 92 % of rail ends
PIECE_MAX = 80.0          # longest piece; longer runs get Middle nodes, as the mod's joins do
ROAD_CLEAR = 13.0         # a built road's centre this close to the throat's is under it
STATION_TRACK = "Train Station Track"
THETAS = (14.0, 16.0, 18.0, 20.0, 22.0, 25.0, 28.0)
LMINS = (24.0, 32.0, 44.0)
MARGINS = tuple(range(60, 621, 20))
SEA_CUT = 40.5


def unit(v):
    n = math.hypot(v[0], v[1])
    return np.array([v[0] / n, v[1] / n]) if n > 1e-9 else np.zeros(2)


def middle_points(sp, sd, ep, ed):
    """NetSegment.CalculateMiddlePoints with smooth ends, flat (as make_stations.middle_points)."""
    dv = ep - sp
    dist = math.hypot(*dv)
    dn = dv / dist if dist > 0 else dv
    if sd @ dn > 0.999 and ed @ dn < -0.999:
        return sp + sd * dist * 0.3, ep + ed * dist * 0.3
    if sd @ ed >= -0.999:
        den = sd[0] * ed[1] - sd[1] * ed[0]
        if abs(den) > 1e-9:
            u = (dv[0] * ed[1] - dv[1] * ed[0]) / den
            v = (dv[0] * sd[1] - dv[1] * sd[0]) / den
            u = min(max(u, dist * 0.1), dist)
            v = min(max(v, dist * 0.1), dist)
            s = u + v
            return sp + sd * min(u, s * 0.3), ep + ed * min(v, s * 0.3)
    return sp + sd * dist * 0.3, ep + ed * dist * 0.3


def bez(B, n):
    t = np.linspace(0, 1, n)[:, None]
    u = 1 - t
    return u ** 3 * B[0] + 3 * u * u * t * B[1] + 3 * u * t * t * B[2] + t ** 3 * B[3]


def radius_of(P):
    """Least radius of a polyline sampled every few metres (from points 3 apart)."""
    if len(P) < 7:
        return math.inf
    a, b, c = P[:-6], P[3:-3], P[6:]
    ab, bc, ca = np.hypot(*(b - a).T), np.hypot(*(c - b).T), np.hypot(*(a - c).T)
    cross = np.abs((b - a)[:, 0] * (c - a)[:, 1] - (b - a)[:, 1] * (c - a)[:, 0])
    r = np.where(cross > 1e-6, ab * bc * ca / np.maximum(2 * cross, 1e-9), np.inf)
    return float(r.min())


class Throat:
    """Nodes (key -> [x, z], y later) and pieces (dicts with a, b, ad, dd) being laid out."""

    def __init__(self):
        self.nodes, self.kind, self.pieces = {}, {}, []
        self._n = 0

    def node(self, p, kind="N", key=None):
        if key is None:
            self._n += 1
            key = f"n{self._n}"
        self.nodes[key] = np.array(p, float)
        self.kind[key] = kind
        return key

    def straight(self, ka, kb):
        A, D = self.nodes[ka], self.nodes[kb]
        L = math.hypot(*(D - A))
        n = max(1, int(math.ceil(L / PIECE_MAX - 1e-9)))
        g = unit(D - A)
        prev = ka
        for i in range(1, n + 1):
            k = kb if i == n else self.node(A + (D - A) * i / n)
            self.pieces.append({"a": prev, "b": k, "ad": g, "dd": -g})
            prev = k

    def curve(self, ka, sd, kb, ld):
        """The mod's JoinTrack shape from node ka leaving along sd to node kb leaving along ld."""
        S, L = self.nodes[ka], self.nodes[kb]
        k = 0.35 * math.hypot(*(L - S))
        B = np.array([S, S + sd * k, L + ld * k, L])
        P = bez(B, 200)
        length = float(np.sum(np.hypot(*np.diff(P, axis=0).T)))
        n = max(1, int(math.ceil(length / PIECE_MAX - 1e-9)))
        tan = lambda t: unit(3 * (1 - t) ** 2 * (B[1] - B[0]) + 6 * (1 - t) * t * (B[2] - B[1]) + 3 * t * t * (B[3] - B[2]))
        prev = ka
        for i in range(1, n + 1):
            t0, t1 = (i - 1) / n, i / n
            k_ = kb if i == n else self.node(bez(B, 2 * n + 1)[2 * i])
            self.pieces.append({"a": prev, "b": k_, "ad": tan(t0), "dd": -tan(t1)})
            prev = k_

    def finish(self, ys, yL, kL):
        """Heights, the game's curve of every piece, and lengths. The yard is level at the
        station's height out to the nearest platform end's distance from the line's loose end,
        and the trunk runs evenly from there to the line."""
        adj = {}
        for i, p in enumerate(self.pieces):
            A, D = self.nodes[p["a"]], self.nodes[p["b"]]
            b1, b2 = middle_points(A, p["ad"], D, p["dd"])
            p["B"] = np.array([A, b1, b2, D])
            n = max(3, int(math.hypot(*(D - A)) / 2) + 2)
            p["P"] = bez(p["B"], n)
            p["len"] = float(np.sum(np.hypot(*np.diff(p["P"], axis=0).T)))
            adj.setdefault(p["a"], []).append((p["b"], i))
            adj.setdefault(p["b"], []).append((p["a"], i))
        dist = {kL: 0.0}
        todo = [kL]
        while todo:                                  # it is a tree: one way from L to each node
            k = todo.pop()
            for k2, i in adj.get(k, []):
                if k2 not in dist:
                    dist[k2] = dist[k] + self.pieces[i]["len"]
                    todo.append(k2)
        self.adj, self.dist = adj, dist
        dmin = min(dist[k] for k, v in self.kind.items() if v == "E")
        self.y = {k: yL + (ys - yL) * min(1.0, dist.get(k, dmin) / dmin) for k in self.nodes}
        for p in self.pieces:
            p["grade"] = abs(self.y[p["b"]] - self.y[p["a"]]) / max(p["len"], 1e-6)


def station_frame(pl):
    """The terminus's open ends sorted across, the direction out of the platforms (u), across (v),
    and each open end's partner (the buffer end of its track)."""
    tr, op = pl["track"], pl["open"]
    ends, outs = [], []
    for i in range(0, len(tr) - 1, 2):
        for o, b in ((i, i + 1), (i + 1, i)):
            if op[o] and not op[b]:
                ends.append((tr[o], tr[b]))
                outs.append(tr[o] - tr[b])
    u = unit(np.sum(outs, axis=0))
    v = np.array([-u[1], u[0]])
    ends.sort(key=lambda e: float(e[0] @ v))
    return u, v, ends


def lay(u, v, ends, L, lo, m, theta, lmin):
    """The throat for trunk track m and ladder angle theta (degrees), with the outermost branch
    lmin long; L is the loose end and lo the direction leaving it towards the station. None when
    it does not fit."""
    th = math.radians(theta)
    E = [e[0] for e in ends]
    s0 = float(np.mean([p @ u for p in E]))
    ls = [float(p @ v) for p in E]
    span = max(ls[m] - ls[0], ls[-1] - ls[m])
    sQ = s0 + lmin + span / math.tan(th)
    sL = float(L @ u)
    if sL - sQ < 40.0:
        return None
    t = Throat()
    ek = [t.node(p, "E", f"E{k}") for k, p in enumerate(E)]
    kL = t.node(L, "L", "L")
    Q = u * sQ + v * ls[m]
    kQ = t.node(Q, "J", "Q")
    t.straight(kQ, ek[m])
    for sign, ks in ((-1, range(m - 1, -1, -1)), (1, range(m + 1, len(E)))):
        ks = list(ks)
        if not ks:
            continue
        g = -u * math.cos(th) + v * sign * math.sin(th)
        prev = kQ
        for n_, k in enumerate(ks):
            J = Q + g * abs(ls[k] - ls[m]) / math.sin(th)
            kJ = t.node(J, "J" if n_ < len(ks) - 1 else "B", f"J{k}")
            t.pieces.append({"a": prev, "b": kJ, "ad": g, "dd": -g})
            t.straight(kJ, ek[k])
            prev = kJ
    t.curve(kQ, u, kL, lo)
    return t


def check(t, net, w, ends, line_seg, n_loose, kL, rlim, max_grade, frame):
    """What is wrong with a laid throat (the problems), and its numbers."""
    why, info = [], {}
    # 1. the turns a train makes on its way from each platform to the line
    worst = 0.0
    for k in [k for k, v in t.kind.items() if v == "E"]:
        path, node = [], k
        while node != kL:
            nxt = min(t.adj[node], key=lambda e: t.dist[e[0]])
            path.append((node, nxt[1]))
            node = nxt[0]
        for (n1, i1), (n2, i2) in zip(path, path[1:]):
            p1, p2 = t.pieces[i1], t.pieces[i2]
            d_in = p1["dd"] if p1["b"] == n2 else p1["ad"]      # leaving n2 back along p1
            d_out = p2["ad"] if p2["a"] == n2 else p2["dd"]     # leaving n2 along p2
            turn = 180.0 - math.degrees(math.acos(max(-1.0, min(1.0, float(d_in @ d_out)))))
            worst = max(worst, turn)
    info["worstTurn"] = round(worst, 1)
    if worst > MAX_TURN:
        why.append(f"a train turns {worst:.0f} degrees at a node")
    # 2. the corner rule: the throat, the station's own track and the line's last piece
    segs = []
    for i, p in enumerate(t.pieces):
        B3 = [[q[0], t.y[p["a"]] if j == 0 else t.y[p["b"]], q[1]] for j, q in enumerate(p["B"])]
        segs.append({"id": i, "a": p["a"], "b": p["b"], "prefab": "Train Track", "bez": B3, "invert": True})
    for k, (E, Bf) in enumerate(ends):
        segs.append({"id": f"st{k}", "a": f"buf{k}", "b": f"E{k}", "prefab": STATION_TRACK, "halfWidth": HW,
                     "bez": [[*q[:1], 0, q[1]] for q in (Bf, Bf + (E - Bf) / 3, Bf + 2 * (E - Bf) / 3, E)], "invert": True})
    s = net.rail[line_seg]
    A2, D2 = s["A"][[0, 2]], s["D"][[0, 2]]
    b1, b2 = middle_points(A2, unit(s["ad"][[0, 2]]), D2, unit(s["dd"][[0, 2]]))
    la, lb = ("L", "far") if s["a"] == n_loose else ("far", "L")
    segs.append({"id": "line", "a": la, "b": lb, "prefab": s["prefab"], "invert": True,
                 "bez": [[q[0], 0, q[1]] for q in (A2, b1, b2, D2)]})
    res, kinds = corners.analyse({}, segs)
    spans = {i: corners.span(res[i]) for i in range(len(t.pieces))}
    least = min(spans.values())
    info["leastSpan"] = round(least, 1)
    info["nodeTypes"] = {k: kinds.get(k) for k in t.nodes if t.kind[k] in ("J", "B")}
    if least < MIN_SPAN:
        i = min(spans, key=spans.get)
        why.append(f"a piece keeps {least:.1f} m once its junctions are cut ({t.pieces[i]['a']}-{t.pieces[i]['b']})")
    if any(res[i].get("whole_a") or res[i].get("whole_b") for i in range(len(t.pieces))):
        why.append("a piece is swallowed whole by a junction")
    cutat = {}
    for i in range(len(t.pieces)):
        r = res[i]
        cutat[(i, t.pieces[i]["a"])] = max(r["cut_a"])
        cutat[(i, t.pieces[i]["b"])] = max(r["cut_b"])
    info["longestCut"] = round(max(cutat.values()), 1)
    # 3. overlaps between pieces
    close = math.inf
    for i in range(len(t.pieces)):
        for j in range(i + 1, len(t.pieces)):
            p, q = t.pieces[i], t.pieces[j]
            shared = {p["a"], p["b"]} & {q["a"], q["b"]}
            P, Qp = p["P"], q["P"]
            lim = CLEAR
            if shared:
                n = shared.pop()
                keep = lambda X, pc, ii: X[np.hypot(*(X - t.nodes[n]).T) > max(cutat[(ii, n)] + 0.5, CLEAR)]
                P, Qp = keep(P, p, i), keep(Qp, q, j)
                lim = CLEAR_SHARED
                if not len(P) or not len(Qp):
                    continue
            dmin = float(cKDTree(Qp).query(P)[0].min())
            close = min(close, dmin / lim * CLEAR)
            if dmin < lim:
                why.append(f"pieces {p['a']}-{p['b']} and {q['a']}-{q['b']} come within {dmin:.1f} m")
                break
        else:
            continue
        break
    info["closest"] = round(close, 1)
    allP = np.concatenate([p["P"] for p in t.pieces])
    # 4. other rail and built roads under it
    cut = set(w["cut"])
    rest = [i for i in range(len(net.rail)) if i not in cut and i != line_seg]
    if rest:
        rp = np.concatenate([net.rail[i]["P"][:, [0, 2]] for i in rest])
        near = rp[(np.abs(rp[:, 0] - allP[:, 0].mean()) < 800) & (np.abs(rp[:, 1] - allP[:, 1].mean()) < 800)]
        if len(near) and (cKDTree(near).query(allP)[0] < CLEAR).any():
            why.append("other rail within 10 m of the throat")
    rd = net.allroad
    rd = rd[(np.abs(rd[:, 0] - allP[:, 0].mean()) < 800) & (np.abs(rd[:, 1] - allP[:, 1].mean()) < 800)]
    under = int((cKDTree(allP).query(rd)[0] < ROAD_CLEAR).sum()) if len(rd) else 0
    info["roadUnder"] = under * 4
    if under:
        why.append(f"{under * 4} m of built road under the throat")
    # 5. curves and grades
    trunk = [p for p in t.pieces if t.dist[p["a"]] < t.dist["Q"] - 1 or t.dist[p["b"]] < t.dist["Q"] - 1]
    rtrunk = min([radius_of(p["P"]) for p in trunk] or [math.inf])
    info["trunkRadius"] = round(rtrunk, 0) if math.isfinite(rtrunk) else None
    if rtrunk < rlim:
        why.append(f"the trunk curves at {rtrunk:.0f} m radius")
    g = max(p["grade"] for p in t.pieces)
    info["steepest"] = round(g, 4)
    if g > max_grade + 1e-6:
        why.append(f"the throat climbs {100 * g:.1f} %")
    # 6. ground
    Y = np.concatenate([t.y[p["a"]] + (t.y[p["b"]] - t.y[p["a"]]) * np.linspace(0, 1, len(p["P"])) for p in t.pieces])
    G = frame.ground(allP[:, 0], allP[:, 1])
    info["dig"] = round(float(max(0.0, (G - Y).max())), 1)
    info["fill"] = round(float(max(0.0, (Y - G).max())), 1)
    sea = float((G < SEA_CUT).mean())
    if sea > 0.02:
        why.append(f"{100 * sea:.0f} % of the throat is over the sea")
    info["length"] = round(sum(p["len"] for p in t.pieces), 0)
    info["pieces"] = len(t.pieces)
    info["turnouts"] = sum(1 for v in t.kind.values() if v == "J")
    return why, info


def design_best(net, w, rlim, max_grade, frame, verbose=False):
    """The best throat for placement w (a terminus): tries the line taken out further and further
    (the station command's margin), each platform track as the trunk, and ladder angles and
    lengths; returns (throat dict for the plan, the Throat, the cut, the loose node) for the
    shortest that passes every check, or the least bad with its problems."""
    pl, T, d = w["pl"], w["T"], w["d"]
    u, v, ends = station_frame(pl)
    best, worst = None, None
    tried, seen, fails = 0, set(), {}
    for margin in MARGINS:
        if best is not None and margin > best[4] + 100:
            break                        # the throat only gets longer from here
        cutset, loose = net.cut(T, d, pl["along0"], pl["along1"], pl["corridor"], margin)
        if len(loose) != 1 or loose[0][0] in seen:
            continue                     # a wider margin that leaves the same loose end lays the same throat
        seen.add(loose[0][0])
        kinds = {net.rail[i]["prefab"] for i in cutset} - {"Train Track"}
        if kinds:
            continue
        n, si = loose[0]
        L3 = net.node_pos(n, si)
        L, lo = L3[[0, 2]], net.node_out(n, si)
        for m in range(len(ends)):
            for th in THETAS:
                for lmin in LMINS:
                    t = lay(u, v, ends, L, lo, m, th, lmin)
                    if t is None:
                        continue
                    tried += 1
                    t.finish(w["y"], float(L3[1]), "L")
                    ww = dict(w, cut=sorted(cutset))
                    why, info = check(t, net, ww, ends, si, n, "L", rlim, max_grade, frame)
                    # shortest first, then the most room at the junctions, then the least line taken out
                    score = info["length"] + 4 * max(0.0, 12 - info["leastSpan"]) + margin * 0.2
                    cand = (score, t, why, info, margin, cutset, loose, m, th, lmin)
                    for y_ in why[:1]:
                        k_ = re.sub(r"\d+(\.\d+)?", "N", y_.split(" (")[0])
                        k_ = "pieces come too close" if k_.startswith("pieces ") else k_
                        fails[k_] = fails.get(k_, 0) + 1
                    if verbose and not why:
                        print(f"    good: margin {margin}, trunk {m}, {th:.0f} deg, outer {lmin:.0f} m: "
                              f"{info['length']:.0f} m, least span {info['leastSpan']}, closest {info['closest']}, "
                              f"trunk r {info['trunkRadius']}, score {score:.0f}")
                    if not why and (best is None or score < best[0]):
                        best = cand
                    bad = len(why) * 10000 + score
                    if worst is None or bad < worst[0]:
                        worst = (bad,) + cand[1:]
    if verbose:
        print(f"  tried {tried} throats; the first problem of those that fail: "
              + ", ".join(f"{k} {n_}" for k, n_ in sorted(fails.items(), key=lambda kv: -kv[1])))
    c = best or worst
    if c is None:
        return None
    _, t, why, info, margin, cutset, loose, m, th, lmin = c
    out = {"margin": margin, "trunkTrack": m, "ladderAngle": th, "outerBranch": lmin, "problems": why,
           "checks": info, "loose": int(loose[0][0]),
           "nodes": {k: [round(float(p[0]), 2), round(float(t.y[k]), 2), round(float(p[1]), 2)] for k, p in t.nodes.items()},
           "kinds": dict(t.kind),
           "platforms": [[[round(float(q[0]), 2), round(float(q[1]), 2)] for q in e] for e in ends],
           "pieces": [{"a": p["a"], "b": p["b"], "ad": [round(float(x), 5) for x in p["ad"]],
                       "dd": [round(float(x), 5) for x in p["dd"]], "length": round(p["len"], 1),
                       "grade": round(p["grade"], 4)} for p in t.pieces]}
    return out, t, sorted(cutset), loose


def lines_for(throat):
    """The data lines the mod's station command takes after the prefab for joins=throat:
         E key x z         an open end of the station or the loose end of the line, nearest x z
         N key x y z       a new Train Track node
         S keyA keyB invert sdx sdz edx edz   a Train Track piece from A to B leaving each along
                                              the direction given (flat)"""
    out = []
    for k, p in throat["nodes"].items():
        if throat["kinds"][k] in ("E", "L"):
            out.append(f"E {k} {p[0]} {p[2]}")
    for k, p in throat["nodes"].items():
        if throat["kinds"][k] not in ("E", "L"):
            out.append(f"N {k} {p[0]} {p[1]} {p[2]}")
    for p in throat["pieces"]:
        out.append(f"S {p['a']} {p['b']} 1 {p['ad'][0]} {p['ad'][1]} {p['dd'][0]} {p['dd'][1]}")
    return out


def draw(dr, P, throat, width=3, colour=(240, 150, 0), node_colour=(200, 0, 0), clip=None):
    """Draw a throat from the plan with P(x, z) -> pixel: its pieces as the game's curves, its
    turnouts as dots. clip (x0, y0, x1, y1) keeps the drawing inside those pixels."""
    inside = (lambda q: True) if clip is None else \
        (lambda q: clip[0] + width <= q[0] <= clip[2] - width and clip[1] + width <= q[1] <= clip[3] - width)
    nodes = {k: np.array([v[0], v[2]]) for k, v in throat["nodes"].items()}
    for p in throat["pieces"]:
        A, D = nodes[p["a"]], nodes[p["b"]]
        b1, b2 = middle_points(A, np.array(p["ad"]), D, np.array(p["dd"]))
        pts = [P(q[0], q[1]) for q in bez(np.array([A, b1, b2, D]), 48)]
        for q1, q2 in zip(pts, pts[1:]):
            if inside(q1) and inside(q2):
                dr.line([q1, q2], fill=colour, width=width)
    for k, kind in throat["kinds"].items():
        if kind in ("J", "B"):
            x, y = P(*nodes[k])
            r = max(2, width)
            if inside((x, y)):
                dr.ellipse([x - r, y - r, x + r, y + r], fill=node_colour)


def aerial_picture(plan_entry, out, size=None):
    """The throat over LINZ's aerial photo, with the real yard from OpenStreetMap (main lines
    magenta, yard and sidings white), the built railway cyan and the station's own track
    white on black."""
    import aerial
    from PIL import ImageDraw
    import netbuild as nb
    frame = nb.Frame("true scale/Wellington with roads.png", -41.27, 174.82, 1.0)
    th = plan_entry["throat"]
    pts = np.array([[v[0], v[2]] for v in th["nodes"].values()] + [q for e in th.get("platforms", []) for q in e])
    X, Z = (pts.min(axis=0) + pts.max(axis=0)) / 2
    size = size or float(max(np.ptp(pts, axis=0)) + 160)
    img = aerial.photo(float(X), float(Z), size, 18)
    dr = ImageDraw.Draw(img)
    sc = img.width / size
    P = lambda x, z: ((x - X + size / 2) * sc, (Z + size / 2 - z) * sc)
    osm = os.path.join(nb.ROOT, "cache", "osm", "roads.json")
    if os.path.exists(osm):
        for el in json.load(open(osm, encoding="utf-8"))["elements"]:
            tg = el.get("tags", {})
            if el["type"] == "way" and tg.get("railway") == "rail":
                dr.line([P(*frame.xz(g)) for g in el["geometry"]], fill=(255, 255, 255) if tg.get("service") else (255, 0, 255), width=1)
    import make_stations as ms
    rail = ms.load_segments(os.path.join(nb.ROOT, "true scale", "Wellington railways.xml"), lambda p: p.startswith("Train"))
    for s in rail:
        dr.line([P(q[0], q[2]) for q in s["P"]], fill=(0, 230, 255), width=2)
    for E, Bf in th.get("platforms", []):
        dr.line([P(*Bf), P(*E)], fill=(0, 0, 0), width=6)
        dr.line([P(*Bf), P(*E)], fill=(255, 255, 255), width=3)
    draw(dr, P, th, width=4)
    for k, v in th["nodes"].items():
        if th["kinds"][k] in ("E", "L"):
            x, y = P(v[0], v[2])
            dr.rectangle([x - 4, y - 4, x + 4, y + 4], outline=(255, 255, 255), width=2)
    c = th["checks"]
    aerial.scale_bar(img, size, f"Wellington throat (orange): {c['turnouts']} junctions, {c['length']:.0f} m of track; "
                                "station track white on black, built line cyan, real yard thin white and magenta")
    return shrink_shots.save_agent(img, out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--station", default="Wellington")
    ap.add_argument("--aerial", action="store_true", help="draw it over the aerial photo")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    import make_stations as ms
    plan = json.load(open(ms.PLAN, encoding="utf-8"))
    e = next((s for s in plan["stations"] if s["name"] == a.station), None)
    if e is None or not e.get("throat"):
        sys.exit(f"no throat for {a.station} in the plan: run scripts/make_stations.py first")
    th = e["throat"]
    c = th["checks"]
    print(f"{a.station}: trunk on platform track {th['trunkTrack']}, ladder at {th['ladderAngle']:.0f} degrees, "
          f"margin {th['margin']} m; {c['pieces']} pieces, {c['turnouts']} turnouts, {c['length']:.0f} m of track")
    print(f"  worst turn {c['worstTurn']} degrees, least piece left after its cuts {c['leastSpan']} m, longest cut "
          f"{c['longestCut']} m, closest pieces {c['closest']} m, trunk radius {c['trunkRadius']} m, steepest "
          f"{100 * c['steepest']:.1f} %, dig {c['dig']} m, fill {c['fill']} m, road under {c['roadUnder']} m")
    print("  problems: " + ("; ".join(th["problems"]) or "none"))
    if a.aerial:
        out = a.out or os.path.join(ms.ROOT, "shots", "wellington_throat.jpg")
        print("  wrote " + aerial_picture(e, out))


if __name__ == "__main__":
    main()
