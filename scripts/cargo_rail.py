"""Join each cargo hub's own rail siding to the railway (10 December 2026).

    python scripts/cargo_rail.py --map 1.5x [--dump FILE] [--dry]

The cargo hub (Mass Transit's "Cargo Hub", CentrePort's container terminal) comes with its own
siding, the game's "Train Cargo Track Elevated", with a dead end at each side of the lot. Cargo
trains reach it only if one end is joined to the railway, as a player joins it with track. The
build's railways are the passenger lines, so on the 1.5x and 1.75x maps the siding stood alone
and no cargo train could reach the hub. This lays one Train Track from an end of each siding to
the main line:

  - leaving the siding's end in its own line, and joining the main line along it, the way a set
    of points does (a split of the main line, at least SPLIT_CLEAR from its nodes), facing so a
    train from the nearest of the railway's outside connections runs straight on to it (trains
    can't reverse on the way);
  - no tighter than RADIUS anywhere, no piece steeper than GRADE (node heights eased at most
    CUT_MAX off the ground), over land (but for SEA_FREE beside the hub, whose lot stands half
    over the water, where the track raises the ground under it), at most LINK_MAX long;
  - clear of every other piece (an elevated or bridge piece at least HEAD_ROOM over it, and its
    pillars, excepted), but crossing ordinary ground streets at grade, at no less than CROSS_ANGLE
    and at least CROSS_CLEAR from a street's node: each crossing is a node shared by the street
    (split there) and the track, which the game makes a level crossing;
  - its last piece into the main line at least JOIN_RUN long (a shallow junction cuts far back),
    and elevated track where it runs over the water's edge beside the hub;
  - the shortest such link over both ends.

A siding already joined to a track is left alone; one with no link within LINK_MAX is
reported. Built through the bridge mod's build command, like harbour_links.py, whose curve,
node and height rules it shares. Without --dump the game is dumped first; --dry plans only.
"""
import argparse
import json
import math
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import check_net
import game
import harbour_links as hl
import maps

SIDING = "Train Cargo Track"
PIECE = "Train Track"
PIECE_ELEVATED = "Train Track Elevated"
INLINE_COST = 300.0      # metres: a join in line with the main line (drawn over it near the points) counts this much longer
DIVERGE = 10.0           # degrees: the angle the link leaves the main line at, as points do
JOIN_RUN = 90.0          # metres: the last piece into the main line is at least this long
HALF = 4.0               # metres: Train Track's half width
LINK_MAX = 2500.0
RADIUS = 120.0           # metres: the tightest curve on the link
GRADE = 0.03
CUT_MAX = 3.0
SPLIT_CLEAR = 30.0       # metres: a join this far at least from the main line's own nodes
CROSS_ANGLE = 35.0       # degrees: the shallowest a street may be crossed
CROSS_CLEAR = 25.0       # metres: a crossing this far at least from the street's nodes
CLEAR = 2.0
END_FREE = 40.0          # metres from each end where the hub's own pieces and the main line may be near
HEAD_ROOM = 7.0
SEA_FREE = 120.0         # metres from the siding's end where the link may be at the water's edge
HANDLES = (120.0, 250.0, 400.0, None)   # metres: the lead-outs tried at each end of the curve
TARGET_STEP = 2          # try every second sample of the main line's pieces
MAIN_NOT = ("Elevated", "Bridge", "Tunnel", "Slope", "Station", "Cargo")


def main_line(s):
    pf = s.get("prefab") or ""
    return pf.startswith("Train Track") and not any(w in pf for w in MAIN_NOT) \
        and "Untouchable" not in (s.get("flags") or "")


def crossable(s):
    """An ordinary ground street the track may cross at grade."""
    return hl.is_street(s)


def seg_cross(p1, p2, q1, q2):
    """Where plan segment p1-p2 crosses q1-q2: (t along p, u along q) or None."""
    r, s_ = p2 - p1, q2 - q1
    den = r[0] * s_[1] - r[1] * s_[0]
    if abs(den) < 1e-9:
        return None
    d = q1 - p1
    t = (d[0] * s_[1] - d[1] * s_[0]) / den
    u = (d[0] * r[1] - d[1] * r[0]) / den
    if 0.0 <= t <= 1.0 and 0.0 <= u <= 1.0:
        return t, u
    return None


def plan(dump, ground):
    segs = dump["segments"]
    nodes = {n["id"]: n for n in dump["nodes"]}
    at = {}
    for s in segs:
        for e in (s["a"], s["b"]):
            at.setdefault(e, []).append(s)
    pts = {s["id"]: hl.bez_points(s) for s in segs}
    byid = {s["id"]: s for s in segs}
    wide = [s for s in segs if s.get("halfWidth", 0) > 0]
    over = lambda s: any(w in (s.get("prefab") or "") for w in hl.OVERHEAD)
    obs_id = np.concatenate([[s["id"]] * len(pts[s["id"]]) for s in wide])
    obs_xz = np.concatenate([pts[s["id"]][:, [0, 2]] for s in wide])
    obs_half = np.concatenate([[float(s["halfWidth"])] * len(pts[s["id"]]) for s in wide])
    obs_y = np.concatenate([pts[s["id"]][:, 1] if over(s) else np.full(len(pts[s["id"]]), -1e9) for s in wide])
    piers = [(n["pos"][0], n["pos"][2], s["id"]) for s in wide if over(s)
             for n in (nodes[s["a"]], nodes[s["b"]]) if "OnGround" not in (n.get("flags") or "")]
    if piers:
        pa = np.array(piers)
        obs_xz = np.concatenate([obs_xz, pa[:, :2]])
        obs_id = np.concatenate([obs_id, pa[:, 2].astype(int)])
        obs_half = np.concatenate([obs_half, np.full(len(pa), hl.PILLAR)])
        obs_y = np.concatenate([obs_y, np.full(len(pa), -1e9)])
    streets = [s for s in segs if crossable(s)]
    mains = [s for s in segs if main_line(s)]
    # where the cargo trains come from: the railway's outside connections
    outs = [np.asarray(nodes[e]["pos"], float)[[0, 2]] for s in segs if "Train Connection" in (s.get("prefab") or "")
            for e in (s["a"], s["b"]) if "Outside" in (nodes[e].get("flags") or "")]
    out = []
    sidings = [s for s in segs if (s.get("prefab") or "").startswith(SIDING)]
    for sd in sidings:
        ends = [e for e in (sd["a"], sd["b"]) if len(at[e]) == 1]
        mid = np.asarray(pts[sd["id"]][len(pts[sd["id"]]) // 2])
        item = {"siding": [round(float(mid[0])), round(float(mid[2]))], "segment": sd["id"]}
        if len(ends) < 2:
            item["status"] = "joined already"
            out.append(item)
            continue
        own = {sd["id"]}
        best = None
        for e in ends:
            P = np.asarray(nodes[e]["pos"], float)
            bz = np.asarray(sd["bez"], float)
            out_dir = (bz[0] - bz[1] if sd["a"] == e else bz[3] - bz[2])[[0, 2]]
            out_dir /= (np.linalg.norm(out_dir) or 1.0)
            # the hub's own pieces near the siding's end don't count as obstacles there
            near_own = {i for i in set(obs_id.tolist())
                        if byid.get(i) and "Untouchable" in (byid[i].get("flags") or "")
                        and np.hypot(*(pts[i][:, [0, 2]] - P[[0, 2]]).T).min() < 250.0}
            for m in mains:
                q = pts[m["id"]]
                A_, B_ = np.asarray(nodes[m["a"]]["pos"], float), np.asarray(nodes[m["b"]]["pos"], float)
                for k in range(1, len(q) - 1, TARGET_STEP):
                    Q = q[k]
                    if math.hypot(Q[0] - P[0], Q[2] - P[2]) > LINK_MAX:
                        continue
                    if min(math.hypot(Q[0] - A_[0], Q[2] - A_[2]), math.hypot(Q[0] - B_[0], Q[2] - B_[2])) < SPLIT_CLEAR:
                        continue
                    tan = (q[k + 1] - q[k - 1])[[0, 2]]
                    tan /= (np.linalg.norm(tan) or 1.0)
                    # the link must leave the main line the way a train from the outside
                    # connection is already going, so v (the way the link arrives) points back
                    # towards the connection
                    if outs:
                        C_ = min(outs, key=lambda o: np.hypot(*(o - Q[[0, 2]])))
                        tan = tan if tan @ (C_ - Q[[0, 2]]) > 0 else -tan
                        facing = (tan,)
                    else:
                        facing = (tan, -tan)
                    # leave the main line at DIVERGE to the side the hub is on, as real points do,
                    # rather than run over it in line
                    def splay(v_):
                        side = np.sign(v_[0] * (P[2] - Q[2]) - v_[1] * (P[0] - Q[0])) or 1.0
                        a_ = math.radians(DIVERGE) * side
                        return np.array([v_[0] * math.cos(a_) - v_[1] * math.sin(a_),
                                         v_[0] * math.sin(a_) + v_[1] * math.cos(a_)])
                    tries = [(splay(v_), h_, 0.0) for v_ in facing for h_ in HANDLES] \
                        + [(v_, h_, INLINE_COST) for v_ in facing for h_ in HANDLES]
                    for v, h, extra in tries:
                        xz, dirs, along = hl.bend(P, out_dir, Q, v, handle=h)
                        if best is not None and along[-1] + extra >= best["cost"]:
                            continue
                        if along[-1] > LINK_MAX * 1.3 or hl.tightest(dirs, along, span=20.0) < RADIUS:
                            continue
                        why, crossings = check(P, Q, xz, dirs, along, ground, (obs_xz, obs_id, obs_half, obs_y),
                                               own | near_own, m, at, streets, pts, nodes)
                        if why:
                            continue
                        best = {"from": e, "P": P.tolist(), "Q": Q.tolist(), "main": m["id"], "out": out_dir.tolist(),
                                "v": v.tolist(), "handle": h, "length": float(along[-1]), "crossings": crossings,
                                "cost": float(along[-1]) + extra, "inline": extra > 0}
        if best is None:
            item["status"] = f"no link within {LINK_MAX:.0f} m"
        else:
            item.update(best)
            item["status"] = "link"
        out.append(item)
    return out


def check(P, Q, xz, dirs, along, ground, obs, own, main, at, streets, pts, nodes):
    """Why the link can't be laid (or None), and the streets it crosses: [(segment id, x, z, along)]."""
    obs_xz, obs_id, obs_half, obs_y = obs
    L = along[-1]
    xs, zs = xz[:, 0], xz[:, 1]
    g = np.asarray(ground(xs, zs), float).ravel()
    # the hub's lot stands half over the water, so its first SEA_FREE metres may be at the edge
    if ((g < hl.SEA + 0.5) & (along > SEA_FREE)).any():
        return "over the sea", None
    g[0], g[-1] = P[1], Q[1]
    idx = hl.node_marks(dirs, along)
    ye = hl.eased(g[idx], along[idx], GRADE)
    off = np.abs(ye - g[idx]) if ye is not None else None
    if ye is None or (off[1:-1][along[idx][1:-1] > SEA_FREE]).max(initial=0.0) > CUT_MAX:
        return "too steep", None
    # streets crossed at grade
    lo, hi = xz.min(axis=0) - 30.0, xz.max(axis=0) + 30.0
    crossings, crossed = [], set()
    for s in streets:
        q = pts[s["id"]][:, [0, 2]]
        if (q[:, 0] < lo[0]).all() or (q[:, 0] > hi[0]).all() or (q[:, 1] < lo[1]).all() or (q[:, 1] > hi[1]).all():
            continue
        for j in range(len(q) - 1):
            for i in range(len(xz) - 1):
                c = seg_cross(xz[i], xz[i + 1], q[j], q[j + 1])
                if c is None:
                    continue
                t, u = c
                X = xz[i] + t * (xz[i + 1] - xz[i])
                a_ = along[i] + t * (along[i + 1] - along[i])
                if a_ < END_FREE or a_ > L - END_FREE:
                    return "crosses a street at its end", None
                r, w = xz[i + 1] - xz[i], q[j + 1] - q[j]
                ang = math.degrees(math.acos(min(1.0, abs(float(r @ w)) / (np.linalg.norm(r) * np.linalg.norm(w) + 1e-9))))
                if ang < CROSS_ANGLE:
                    return "crosses a street too shallow", None
                for nid in (s["a"], s["b"]):
                    N = nodes[nid]["pos"]
                    if math.hypot(N[0] - X[0], N[2] - X[1]) < CROSS_CLEAR:
                        return "crosses a street at its junction", None
                crossings.append((s["id"], float(X[0]), float(X[1]), float(a_)))
                crossed.add(s["id"])
    crossings.sort(key=lambda c: c[3])
    for a, b in zip(crossings[:-1], crossings[1:]):
        if b[3] - a[3] < 2 * CROSS_CLEAR:
            return "crossings too close together", None
    reach = 40.0
    box = ((obs_xz[:, 0] > xs.min() - reach) & (obs_xz[:, 0] < xs.max() + reach)
           & (obs_xz[:, 1] > zs.min() - reach) & (obs_xz[:, 1] < zs.max() + reach))
    obs_xz, obs_id, obs_half, obs_y = obs_xz[box], obs_id[box], obs_half[box], obs_y[box]
    ys = np.interp(along, along[idx], ye)
    near_main = {main["id"]} | {s["id"] for e in (main["a"], main["b"]) for s in at[e]}
    for k in range(len(xs)):
        d = np.hypot(obs_xz[:, 0] - xs[k], obs_xz[:, 1] - zs[k])
        close = (d < obs_half + HALF + CLEAR) & (obs_y - ys[k] < HEAD_ROOM)
        if not close.any():
            continue
        for i in set(obs_id[close].tolist()):
            if i in crossed:
                continue
            if i in own and along[k] < END_FREE * 4:
                continue
            if i in near_main and along[k] > L - END_FREE * 2:
                continue
            return f"too near piece {i} at {xs[k]:.0f},{zs[k]:.0f}", None
    return None, crossings


def build_lines(item, ground):
    P, Q = np.asarray(item["P"]), np.asarray(item["Q"])
    xz, dirs, along = hl.bend(P, np.asarray(item["out"]), Q, np.asarray(item["v"]), n=600, handle=item.get("handle"))
    L = along[-1]
    idx = hl.node_marks(dirs, along)
    marks = [along[i] for i in idx]
    cross = item["crossings"]
    # the crossings are nodes of their own; ordinary nodes too near one are dropped
    keep = [a for a in marks[1:-1] if all(abs(a - c[3]) > 15.0 for c in cross)]
    # the last piece runs into the main line at a shallow angle, where the junction cuts far
    # back: no node within JOIN_RUN of the join
    keep = [a for a in keep if a < L - JOIN_RUN]
    stops = sorted([(0.0, "s", None)] + [(a, "n", None) for a in keep]
                   + [(c[3], "c", c) for c in cross] + [(L, "t", None)], key=lambda x: x[0])
    g = np.asarray(ground(np.interp([s[0] for s in stops], along, xz[:, 0]),
                          np.interp([s[0] for s in stops], along, xz[:, 1])), float).ravel()
    g[0], g[-1] = P[1], Q[1]
    ys = hl.eased(g, np.array([s[0] for s in stops]), GRADE)
    if ys is None:
        ys = np.interp([s[0] for s in stops], [0.0, L], [P[1], Q[1]])
    # over the water's edge beside the hub the track is elevated, as the hub's own siding is: a
    # piece is wet if the ground anywhere along it is at the water, and so are its nodes
    sa = [st[0] for st in stops]
    wet_piece = []
    for j in range(len(stops) - 1):
        ss = np.linspace(sa[j], sa[j + 1], 12)
        gg = np.asarray(ground(np.interp(ss, along, xz[:, 0]), np.interp(ss, along, xz[:, 1])), float).ravel()
        wet_piece.append(bool(gg.min() < hl.SEA + 1.0) and stops[j][1] != "c" and stops[j + 1][1] not in ("c", "t"))
    wet = [stops[j][1] == "s" or (j > 0 and wet_piece[j - 1]) or (j < len(wet_piece) and wet_piece[j])
           for j in range(len(stops))]
    lines = ["build", f"E k0 {item['from']}"]
    keys = []
    for j, (a, kind, c) in enumerate(stops):
        key = f"k{j}"
        keys.append(key)
        if kind == "s":
            continue
        if kind == "t":
            lines.append(f"X {key} {item['main']} {Q[0]:.3f} {Q[2]:.3f}")
        elif kind == "c":
            lines.append(f"X {key} {c[0]} {c[1]:.3f} {c[2]:.3f}")
        else:
            x, z = np.interp(a, along, xz[:, 0]), np.interp(a, along, xz[:, 1])
            if wet[j]:
                lines += [f"N {key} {x:.3f} {float(ys[j]):.3f} {z:.3f} {PIECE_ELEVATED}", f"P {key} E"]
            else:
                lines += [f"N {key} {x:.3f} {float(ys[j]):.3f} {z:.3f} {PIECE}", f"P {key} G"]
    for j in range(len(stops) - 1):
        d0 = np.array([np.interp(stops[j][0], along, dirs[:, 0]), np.interp(stops[j][0], along, dirs[:, 1])])
        d1 = np.array([np.interp(stops[j + 1][0], along, dirs[:, 0]), np.interp(stops[j + 1][0], along, dirs[:, 1])])
        d0 /= np.linalg.norm(d0) or 1.0
        d1 /= np.linalg.norm(d1) or 1.0
        pf = PIECE_ELEVATED if wet_piece[j] else PIECE
        lines.append(f"S {keys[j]} {keys[j + 1]} 0 {d0[0]:.5f} 0 {d0[1]:.5f} {-d1[0]:.5f} 0 {-d1[1]:.5f} {pf}")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", required=True, choices=maps.NAMES)
    ap.add_argument("--dump")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    ground = check_net.ground_sampler(maps.get(a.map).land)
    dump = json.load(open(a.dump, encoding="utf-8")) if a.dump else game.ok(game.send(["dump"], timeout=300))
    items = plan(dump, ground)
    if not items:
        print("no cargo sidings in the map")
        return 0
    made = failed = 0
    for it in items:
        head = f"  cargo siding at {it['siding'][0]}, {it['siding'][1]}: "
        if it["status"] != "link":
            print(head + it["status"], flush=True)
            continue
        print(head + f"{it['length']:.0f} m of {PIECE} from its end {it['from']} to the main line at "
              f"{it['Q'][0]:.0f}, {it['Q'][2]:.0f}, crossing {len(it['crossings'])} street(s) at grade", flush=True)
        if a.dry:
            continue
        ans = game.send(build_lines(it, ground), timeout=300)
        if not ans.get("ok") or ans.get("errorCount"):
            failed += 1
            print("    failed: " + json.dumps(ans)[:400], flush=True)
        else:
            made += 1
    print(f"cargo rail links: {made} laid, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
