"""Join each harbour's own road to the street network (10 December 2026).

    python scripts/harbour_links.py --map 1.5x [--dump FILE] [--dry]

A harbour, cargo harbour or ferry terminal comes with its own short road along its front, the
game's "Harbor Road", with a dead end at each side. Its trucks, buses and passengers leave by
that road, so it has to be joined to a street, as a player does by drawing a road to one of its
ends. map_in_game.py clears the network before building a version, which takes away whatever
joined the harbour before, so after every build each harbour stood alone (check_net's islands
on the 1.5x and 1.75x maps, 9 December). This lays one Basic Road from an end of each harbour
road to the nearest street it can reach cleanly:

  - an end of the harbour road (a node with only that road on it), to the nearest point of an
    ordinary ground street (not a motorway, ramp, bridge, tunnel, slope or elevated piece, and
    not a building's own road), or to the street's node when that point is within SNAP_NODE of
    it, within LINK_MAX;
  - with nodes every STEP metres on the ground (the heightmap the build used), no
    sample of it over the sea, no piece steeper than MAX_GRADE (node heights eased off the
    ground for that by at most CUT_MAX);
  - clear of every other piece: no sample of the link nearer any other piece's centre line than
    the two half widths and CLEAR together, except next to its own two ends, where it meets the
    harbour road and the street, and under an elevated or bridge piece at least HEAD_ROOM over it
    and clear of the pillars at its nodes;
  - leaving the harbour road's end in its own line (no kink there) and meeting the street
    either square on or, at a node of the street, straight in where that keeps LEG_CLEAR off the
    node's other pieces; at least MIN_LINK long, bending no more than MAX_BEND in all and nowhere
    tighter than BEND_RADIUS;
  - the shortest such link over both ends.

A harbour road already joined to a street is left alone. One with no clean link within LINK_MAX
gets one laid by looser rules (straight in to a street's node whatever its legs, no length for
the bend) and reported as not clean: where a harbour stands on a street that runs on past it in
line, the junction may draw that link cut back, but the harbour works, which it doesn't left
alone. With no link even then, it is reported. The links are built through the bridge mod's build command (E for the
harbour road's end, X to split the street or E for its node). Without --dump the game is dumped
first; --dry plans and prints without building.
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
import maps

HARBOUR_ROAD = "Harbor Road"
LINK_PIECE = "Basic Road"
LINK_HALF = 8.0          # metres: Basic Road's half width with its pavement
LINK_MAX = 800.0         # metres: the longest link laid
SNAP_NODE = 16.0         # metres: join the street's node instead of splitting the street this near it
STEP = 64.0              # metres between the link's nodes at most
CLEAR = 2.0              # metres between the link's edge and any other piece's edge
END_FREE = 24.0          # metres from each end of the link where its own neighbours are allowed
MAX_GRADE = 0.10
SEA = 40.0
MIN_LINK = 12.0          # metres: the shortest link
BEND_RADIUS = 25.0       # metres: the tightest radius allowed anywhere on a link
LEG_CLEAR = 40.0         # degrees: a link run straight into a street's node keeps this far off its legs
MAX_BEND = 90.0          # degrees: the most a link bends from the harbour road's line to the street's
CUT_MAX = 4.0            # metres: the most a node may be eased off the ground for the grade
PIECE_TURN = 40.0        # degrees: the most one piece of a link turns
PILLAR = 3.0             # metres: the half width of a deck's pillar, at the deck's nodes
MAX_TURN = 100.0         # degrees: the most the street may lie off the harbour road's line
HEAD_ROOM = 7.0          # metres: a link may pass under a deck at least this far over it
OVERHEAD = ("Elevated", "Bridge")
NOT_STREET = ("Highway", "Ramp", "Elevated", "Bridge", "Tunnel", "Slope", "Harbor", "Train", "Track",
              "Path", "Pedestrian", "Dock", "Airplane", "Cargo", "Metro", "Monorail", "Connection")


def bez_points(s, n=24):
    p = np.asarray(s["bez"], float)
    t = np.linspace(0.0, 1.0, n)[:, None]
    return ((1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t ** 2 * p[2] + t ** 3 * p[3])


def is_street(s):
    pf = s.get("prefab") or ""
    return ("Road" in pf and s.get("halfWidth", 0) > 0 and not any(w in pf for w in NOT_STREET)
            and "Untouchable" not in (s.get("flags") or ""))


def harbour_groups(segs, at):
    """The harbour roads, each as (its segments, its open ends, joined to a street already)."""
    hr = [s for s in segs if s.get("prefab") == HARBOUR_ROAD]
    seen, groups = set(), []
    for s in hr:
        if s["id"] in seen:
            continue
        group, todo = [], [s]
        while todo:
            t = todo.pop()
            if t["id"] in seen:
                continue
            seen.add(t["id"])
            group.append(t)
            for e in (t["a"], t["b"]):
                todo += [u for u in at[e] if u.get("prefab") == HARBOUR_ROAD and u["id"] not in seen]
        nodes = {e for t in group for e in (t["a"], t["b"])}
        ids = {t["id"] for t in group}
        joined = any(is_street(u) for e in nodes for u in at[e] if u["id"] not in ids)
        ends = [e for e in nodes if len(at[e]) == 1]
        groups.append((group, ends, joined))
    return groups


DOUBLE_SHARE = 0.5       # a street piece with this share of its length on a harbour road doubles it ...
DOUBLE_ANGLE = 35.0      # ... where it runs within this many degrees of the harbour road's line
HARBOUR_HALF = 8.0       # metres: the Harbor Road's half width


def doubled(dump):
    """Harbours standing on a street that runs along their own Harbor Road: the two roads lie on
    each other with no junction (a crossing and an overlap in the check, and the harbour joined
    only by a link at one end). For each, the street pieces to take away (those lying along the
    harbour road, and any street left ending inside its footprint) and the links that carry the
    street on through the harbour road: from each node the street is left with to the nearer
    harbour road end, leaving the node in the line of the piece taken away. Returns a list of
    {"harbour", "remove": [segment ids], "links": [(harbour end node, street node, out_dir, v)]}."""
    segs = dump["segments"]
    nodes = {n["id"]: n for n in dump["nodes"]}
    at = {}
    for s in segs:
        for e in (s["a"], s["b"]):
            at.setdefault(e, []).append(s)
    pos = lambda e: np.asarray(nodes[e]["pos"], float)
    out = []
    for group, ends, joined in harbour_groups(segs, at):
        if len(ends) != 2:
            continue
        H = np.concatenate([bez_points(t, 32) for t in group])
        Hd = np.concatenate([np.gradient(bez_points(t, 32)[:, [0, 2]], axis=0) for t in group])
        Hd /= np.maximum(np.linalg.norm(Hd, axis=1, keepdims=True), 1e-9)
        lo, hi = H[:, [0, 2]].min(0) - 60, H[:, [0, 2]].max(0) + 60
        gids = {t["id"] for t in group}

        def on_road(q, half):
            d = np.hypot(H[:, 0] - q[0], H[:, 2] - q[2])
            k = int(d.argmin())
            return d[k] < HARBOUR_HALF + half, Hd[k]
        D = set()
        for s in segs:
            if not is_street(s) or s["id"] in gids:
                continue
            q = bez_points(s, 24)
            if ((q[:, [0, 2]] < lo) | (q[:, [0, 2]] > hi)).any(1).all():
                continue
            half = float(s.get("halfWidth", 8.0))
            qd = np.gradient(q[:, [0, 2]], axis=0)
            qd /= np.maximum(np.linalg.norm(qd, axis=1, keepdims=True), 1e-9)
            hits = 0
            for j in range(len(q)):
                inside, hd = on_road(q[j], half)
                if inside and abs(float(qd[j] @ hd)) > math.cos(math.radians(DOUBLE_ANGLE)):
                    hits += 1
            if hits >= DOUBLE_SHARE * len(q):
                D.add(s["id"])
        if not D:
            continue
        # a street left ending inside the footprint goes back to its last node outside it
        byid = {s["id"]: s for s in segs}
        changed = True
        while changed:
            changed = False
            for sid in list(D):
                s = byid[sid]
                for e in (s["a"], s["b"]):
                    if on_road(pos(e), 0.0)[0]:
                        for u in at[e]:
                            if u["id"] not in D and u["id"] not in gids and is_street(u):
                                D.add(u["id"]); changed = True
        if any("Oneway" in (byid[i].get("prefab") or "") for i in D):
            continue                     # a one-way street isn't carried on by a two-way link
        links = []
        for sid in sorted(D):
            s = byid[sid]
            for e, other in ((s["a"], s["b"]), (s["b"], s["a"])):
                if any(u["id"] not in D for u in at[e]) and not on_road(pos(e), 0.0)[0]:
                    if any(l[1] == e for l in links):
                        continue
                    end = min(ends, key=lambda h: float(np.hypot(*(pos(h) - pos(e))[[0, 2]])))
                    seg_h = at[end][0]
                    far = pos(seg_h["b"] if seg_h["a"] == end else seg_h["a"])
                    out_dir = (pos(end) - far)[[0, 2]]
                    out_dir /= (np.linalg.norm(out_dir) or 1.0)
                    # the removed piece's direction arriving at e, so the street carries on in line
                    bz = np.asarray(s["bez"], float)
                    v = (bz[0] - bz[1] if s["a"] == e else bz[3] - bz[2])[[0, 2]]
                    v = v / (np.linalg.norm(v) or 1.0)
                    links.append((end, e, out_dir.tolist(), v.tolist()))
        # where two links leave one harbour road end, the one most in the harbour road's line
        # carries it on; the other is a leg of its own at the junction there, leaving straight
        # for its street (carried on in line it turned right back: a kerb pinched at 69 degrees,
        # Seaview on 1.5x)
        for end in ends:
            mine = [k for k, l in enumerate(links) if l[0] == end]
            if len(mine) < 2:
                continue
            def along_line(k):
                ch = (pos(links[k][1]) - pos(end))[[0, 2]]
                return float(np.asarray(links[k][2]) @ (ch / (np.linalg.norm(ch) or 1.0)))
            first = max(mine, key=along_line)
            for k in mine:
                if k != first:
                    ch = (pos(links[k][1]) - pos(end))[[0, 2]]
                    links[k] = (end, links[k][1], (ch / (np.linalg.norm(ch) or 1.0)).tolist(), links[k][3])
        where = np.mean([pos(e) for t in group for e in (t["a"], t["b"])], axis=0)
        out.append({"harbour": [round(float(where[0])), round(float(where[2]))], "remove": sorted(D), "links": links})
    return out


def splice_lines(dump, link, ground):
    """The build lines for one of doubled()'s links: a Basic Road from the harbour road's end
    to the street's node, leaving the one in its line and arriving at the other in its."""
    nodes = {n["id"]: n for n in dump["nodes"]}
    end, e, out_dir, v = link
    P, Q = np.asarray(nodes[end]["pos"], float), np.asarray(nodes[e]["pos"], float)
    item = {"P": P.tolist(), "Q": Q.tolist(), "out": out_dir, "v": v, "from": end, "to": ["E", e]}
    return build_lines(item, ground)


def bend(P, out_dir, Q, v, n=None, handle=None):
    """The link's line in plan: a cubic leaving P along out_dir (the harbour road carried on, so
    no kink where they meet) and reaching Q along v (square to the street). Returns the points
    (x, z), their directions, and the length along it."""
    chord = math.hypot(Q[0] - P[0], Q[2] - P[2])
    r = 0.39 * chord           # about a circular arc's handles
    if handle:
        r = min(r, handle)
    c = np.array([[P[0], P[2]], [P[0] + out_dir[0] * r, P[2] + out_dir[1] * r],
                  [Q[0] - v[0] * r, Q[2] - v[1] * r], [Q[0], Q[2]]])
    n = n or max(8, int(chord / 3.0) + 1)
    t = np.linspace(0.0, 1.0, n)[:, None]
    xz = (1 - t) ** 3 * c[0] + 3 * (1 - t) ** 2 * t * c[1] + 3 * (1 - t) * t ** 2 * c[2] + t ** 3 * c[3]
    d = 3 * (1 - t) ** 2 * (c[1] - c[0]) + 6 * (1 - t) * t * (c[2] - c[1]) + 3 * t ** 2 * (c[3] - c[2])
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    along = np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(xz, axis=0).T))])
    return xz, d, along


def tightest(dirs, along, span=8.0):
    """The tightest radius along the link, over spans of about span metres."""
    heading = np.unwrap(np.arctan2(dirs[:, 1], dirs[:, 0]))
    step = max(1, int(np.searchsorted(along, span)))
    if len(along) <= step:
        return float("inf")
    dth = np.abs(heading[step:] - heading[:-step])
    ds = along[step:] - along[:-step]
    with np.errstate(divide="ignore"):
        r = np.where(dth > 1e-6, ds / dth, np.inf)
    return float(r.min())


def square_to(s, k, P, Q):
    """The direction square to street s at its sample k, pointing away from P."""
    q = bez_points(s)
    a, b = q[max(k - 1, 0)], q[min(k + 1, len(q) - 1)]
    tx, tz = b[0] - a[0], b[2] - a[2]
    L = math.hypot(tx, tz) or 1.0
    v = np.array([-tz / L, tx / L])
    if v @ np.array([Q[0] - P[0], Q[2] - P[2]]) < 0:
        v = -v
    return v


def plan(dump, ground, relaxed=False):
    segs = dump["segments"]
    nodes = {n["id"]: n for n in dump["nodes"]}
    at = {}
    for s in segs:
        for e in (s["a"], s["b"]):
            at.setdefault(e, []).append(s)
    pts = {s["id"]: bez_points(s) for s in segs}
    streets = [s for s in segs if is_street(s)]
    # every piece with a width, as samples, for the clearance test
    wide = [s for s in segs if s.get("halfWidth", 0) > 0]
    obs_id = np.concatenate([[s["id"]] * len(pts[s["id"]]) for s in wide])
    obs_xz = np.concatenate([pts[s["id"]][:, [0, 2]] for s in wide])
    obs_half = np.concatenate([[float(s["halfWidth"])] * len(pts[s["id"]]) for s in wide])
    obs_y = np.concatenate([pts[s["id"]][:, 1] if any(w in (s.get("prefab") or "") for w in OVERHEAD)
                            else np.full(len(pts[s["id"]]), -1e9) for s in wide])
    piers = [(n["pos"][0], n["pos"][2], s["id"]) for s in wide if any(w in (s.get("prefab") or "") for w in OVERHEAD)
             for n in (nodes[s["a"]], nodes[s["b"]]) if "OnGround" not in (n.get("flags") or "")]
    if piers:
        pa = np.array(piers)
        obs_xz = np.concatenate([obs_xz, pa[:, :2]])
        obs_id = np.concatenate([obs_id, pa[:, 2].astype(int)])
        obs_half = np.concatenate([obs_half, np.full(len(pa), PILLAR)])
        obs_y = np.concatenate([obs_y, np.full(len(pa), -1e9)])
    obs = (obs_xz, obs_id, obs_half, obs_y)
    out = []
    for group, ends, joined in harbour_groups(segs, at):
        gids = {t["id"] for t in group}
        where = np.mean([nodes[e]["pos"] for t in group for e in (t["a"], t["b"])], axis=0)
        item = {"harbour": [round(float(where[0])), round(float(where[2]))], "segments": sorted(gids)}
        if joined:
            item["status"] = "joined already"
            out.append(item)
            continue
        best = None
        for e in ends:
            P = np.asarray(nodes[e]["pos"], float)
            seg = at[e][0]
            # the harbour road's own direction at its end, from its curve's end handle
            bz = np.asarray(seg["bez"], float)
            out_dir = (bz[0] - bz[1] if seg["a"] == e else bz[3] - bz[2])[[0, 2]]
            if np.linalg.norm(out_dir) < 1e-3:
                other = np.asarray(nodes[seg["b"] if seg["a"] == e else seg["a"]]["pos"], float)
                out_dir = (P - other)[[0, 2]]
            out_dir /= (np.linalg.norm(out_dir) or 1.0)
            for s in streets:
                q = pts[s["id"]]
                d = np.hypot(q[:, 0] - P[0], q[:, 2] - P[2])
                k = int(d.argmin())
                if d[k] > LINK_MAX:
                    continue
                Q = q[k]
                target = None
                for nid in (s["a"], s["b"]):
                    N = np.asarray(nodes[nid]["pos"], float)
                    if math.hypot(N[0] - Q[0], N[2] - Q[2]) < SNAP_NODE:
                        target, Q = ("E", nid), N
                if target is None:
                    target = ("X", s["id"])
                L = math.hypot(Q[0] - P[0], Q[2] - P[2])
                if L < MIN_LINK:
                    continue
                u = np.array([Q[0] - P[0], Q[2] - P[2]]) / L
                turn = math.degrees(math.acos(max(-1.0, min(1.0, float(u @ out_dir)))))
                if turn > MAX_TURN:
                    continue
                ways = [square_to(s, k, P, Q)]
                if target[0] == "E":
                    legs = []
                    for t_ in at[target[1]]:
                        far = np.asarray(nodes[t_["b"] if t_["a"] == target[1] else t_["a"]]["pos"], float)
                        lg = (far - Q)[[0, 2]]
                        legs.append(lg / (np.linalg.norm(lg) or 1.0))
                    if relaxed or all(math.degrees(math.acos(max(-1.0, min(1.0, float(-u @ lg))))) >= LEG_CLEAR
                                      for lg in legs):
                        ways.append(u)
                for v in ways:
                    turned = math.acos(max(-1.0, min(1.0, float(v @ out_dir))))
                    if not relaxed and math.degrees(turned) > MAX_BEND:
                        continue
                    xz, dirs, along = bend(P, out_dir, Q, v)
                    if not relaxed and tightest(dirs, along) < BEND_RADIUS:
                        continue
                    cost = along[-1]
                    if best is not None and cost >= best["cost"]:
                        continue
                    why = check_link(P, Q, xz, dirs, along, ground, obs, gids, s, at, target)
                    if why:
                        continue
                    best = {"cost": cost, "from": e, "P": P, "Q": Q, "target": target, "street": s["prefab"],
                            "length": float(along[-1]), "turn": turn, "out": out_dir.tolist(), "v": v.tolist()}
        if best is None:
            item["status"] = f"no clean link within {LINK_MAX:.0f} m"
        else:
            item.update({"status": "link", "from": best["from"], "to": list(best["target"]),
                         "at": [round(float(best["Q"][0]), 1), round(float(best["Q"][2]), 1)],
                         "street": best["street"], "length": round(best["length"], 1),
                         "turn": round(best["turn"]), "P": best["P"].tolist(), "Q": best["Q"].tolist(),
                         "out": best["out"], "v": best["v"]})
        out.append(item)
    return out


def check_link(P, Q, xz, dirs, along, ground, obs, gids, street, at, target):
    """Why the link along xz from P to Q can't be laid, or None."""
    obs_xz, obs_id, obs_half, obs_y = obs
    L = along[-1]
    xs, zs = xz[:, 0], xz[:, 1]
    reach = 40.0
    box = ((obs_xz[:, 0] > xs.min() - reach) & (obs_xz[:, 0] < xs.max() + reach)
           & (obs_xz[:, 1] > zs.min() - reach) & (obs_xz[:, 1] < zs.max() + reach))
    obs_xz, obs_id, obs_half, obs_y = obs_xz[box], obs_id[box], obs_half[box], obs_y[box]
    g = np.asarray(ground(xs, zs), float).ravel()
    if (g < SEA + 0.5).any():
        return "over the sea"
    # the ends are the game's own heights; the middle follows the ground
    ys = g.copy()
    ys[0], ys[-1] = P[1], Q[1]
    # the build's own nodes with their eased heights: too steep only if the ends are too far
    # apart, or easing would leave a node more than CUT_MAX off the ground
    idx = node_marks(dirs, along)
    ye = eased(ys[idx], along[idx])
    if ye is None or np.abs(ye - ys[idx])[1:-1].max(initial=0.0) > CUT_MAX:
        return "too steep"
    # near the street end its neighbours at the joining node are allowed
    near_street = {street["id"]}
    if target[0] == "E":
        near_street |= {s["id"] for s in at[target[1]]}
    else:
        near_street |= {s["id"] for e in (street["a"], street["b"]) for s in at[e]}
    for k in range(len(xs)):
        d = np.hypot(obs_xz[:, 0] - xs[k], obs_xz[:, 1] - zs[k])
        close = (d < obs_half + LINK_HALF + CLEAR) & (obs_y - ys[k] < HEAD_ROOM)
        if not close.any():
            continue
        for i in set(obs_id[close].tolist()):
            if i in gids and along[k] < END_FREE:
                continue
            if i in near_street and along[k] > L - END_FREE - 16.0:
                continue
            return f"too near piece {i} at {xs[k]:.0f},{zs[k]:.0f}"
    return None


def node_marks(dirs, along):
    """Where the link's nodes go (indices into its samples): by length and by turning, so no
    piece is longer than STEP or turns more than PIECE_TURN."""
    L = along[-1]
    heading = np.unwrap(np.arctan2(dirs[:, 1], dirs[:, 0]))
    turned = np.concatenate([[0.0], np.cumsum(np.abs(np.diff(heading)))])
    nseg = max(1, int(math.ceil(L / STEP)), int(math.ceil(math.degrees(turned[-1]) / PIECE_TURN)))
    w = along / L + (turned / turned[-1] if turned[-1] > 1e-6 else 0.0)
    w = w / w[-1]
    idx = [int(np.searchsorted(w, j / nseg)) for j in range(nseg + 1)]
    idx[0], idx[-1] = 0, len(along) - 1
    return idx


def eased(ys, s_, grade=MAX_GRADE):
    """Node heights as near the ground as they can be with no piece steeper than grade; the two
    ends are fixed. None when the ends themselves are too far apart in height."""
    ys = np.asarray(ys, float).copy()
    if abs(ys[-1] - ys[0]) > grade * (s_[-1] - s_[0]) + 1e-6:
        return None
    lo, hi = ys.copy(), ys.copy()
    for k in range(1, len(ys) - 1):          # the band each node can reach from the start
        d = grade * (s_[k] - s_[0])
        ys[k] = min(max(ys[k], ys[0] - d), ys[0] + d)
    for k in range(len(ys) - 2, 0, -1):      # and from the end, walking back
        d = grade * (s_[-1] - s_[k])
        ys[k] = min(max(ys[k], ys[-1] - d), ys[-1] + d)
    for k in range(1, len(ys) - 1):          # then no step steeper than grade, forwards
        d = grade * (s_[k] - s_[k - 1])
        ys[k] = min(max(ys[k], ys[k - 1] - d), ys[k - 1] + d)
    return ys


def build_lines(item, ground):
    P, Q = np.asarray(item["P"]), np.asarray(item["Q"])
    xz, dirs, along = bend(P, np.asarray(item["out"]), Q, np.asarray(item["v"]), n=400)
    idx = node_marks(dirs, along)
    nseg = len(idx) - 1
    g = np.asarray(ground(xz[idx, 0], xz[idx, 1]), float).ravel()
    g[0], g[-1] = P[1], Q[1]
    ys = eased(g, along[idx])
    if ys is None:
        ys = np.interp(along[idx], [0.0, along[-1]], [P[1], Q[1]])
    lines = ["build", f"E h {item['from']}"]
    kind, ref = item["to"]
    lines.append(f"E t {ref}" if kind == "E" else f"X t {ref} {Q[0]:.3f} {Q[2]:.3f}")
    keys = ["h"]
    for j in range(1, nseg):
        x, z = xz[idx[j]]
        y = float(ys[j])
        lines += [f"N m{j} {x:.3f} {y:.3f} {z:.3f} {LINK_PIECE}", f"P m{j} G"]
        keys.append(f"m{j}")
    keys.append("t")
    for j, (a, b) in enumerate(zip(keys[:-1], keys[1:])):
        sd, ed = dirs[idx[j]], -dirs[idx[j + 1]]
        lines.append(f"S {a} {b} 0 {sd[0]:.5f} 0 {sd[1]:.5f} {ed[0]:.5f} 0 {ed[1]:.5f} {LINK_PIECE}")
    return lines


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", required=True, choices=maps.NAMES)
    ap.add_argument("--dump", help="read this dump instead of dumping the game")
    ap.add_argument("--dry", action="store_true")
    a = ap.parse_args()
    m = maps.get(a.map)
    ground = check_net.ground_sampler(m.land)
    dump = json.load(open(a.dump, encoding="utf-8")) if a.dump else game.ok(game.send(["dump"], timeout=300))
    # first the harbours standing on a street along their own road: the street goes through
    # the harbour road instead
    spliced = doubled(dump)
    for sp in spliced:
        print(f"  harbour road at {sp['harbour'][0]}, {sp['harbour'][1]}: a street runs along it; "
              f"{len(sp['remove'])} street piece(s) taken away and {len(sp['links'])} link(s) carry it on "
              f"through the harbour road", flush=True)
        if a.dry:
            continue
        ans = game.send(["remove " + " ".join(str(i) for i in sp["remove"])], timeout=120)
        if not ans.get("ok"):
            print("    remove failed: " + json.dumps(ans)[:300], flush=True)
            continue
        for link in sp["links"]:
            ans = game.send(splice_lines(dump, link, ground), timeout=120)
            if not ans.get("ok") or ans.get("errorCount"):
                print("    link failed: " + json.dumps(ans)[:300], flush=True)
    if spliced and not a.dry and not a.dump:
        dump = game.ok(game.send(["dump"], timeout=300))
    items = plan(dump, ground)
    if any(it["status"].startswith("no clean") for it in items):
        # where no clean link exists, a link that works but may be drawn cut back by the junction
        # (the harbour stands on a street that runs on past it in line) beats a harbour cut off
        loose = {tuple(it["harbour"]): it for it in plan(dump, ground, relaxed=True)}
        for k, it in enumerate(items):
            alt = loose.get(tuple(it["harbour"]))
            if it["status"].startswith("no clean") and alt and alt["status"] == "link":
                alt["relaxed"] = True
                items[k] = alt
    if not items:
        print("no harbour roads in the map")
        return 0
    made = failed = 0
    for it in items:
        head = f"  harbour road at {it['harbour'][0]}, {it['harbour'][1]}: "
        if it["status"] != "link":
            print(head + it["status"], flush=True)
            continue
        print(head + f"{it['length']:.0f} m of {LINK_PIECE} from its end {it['from']} to the {it['street']} "
              f"at {it['at'][0]:.0f}, {it['at'][1]:.0f} ({'its node' if it['to'][0] == 'E' else 'split'}; "
              f"turn {it['turn']} degrees)" + ("; not clean: the junction may draw it cut back" if it.get("relaxed") else ""),
              flush=True)
        if a.dry:
            continue
        ans = game.send(build_lines(it, ground), timeout=300)
        if not ans.get("ok") or ans.get("errorCount"):
            failed += 1
            print("    failed: " + json.dumps(ans)[:300], flush=True)
        else:
            made += 1
    left = sum(1 for it in items if it["status"].startswith("no clean"))
    print(f"harbour links: {made} laid, {failed} failed, {left} with no clean link, "
          f"{sum(1 for it in items if it['status'] == 'joined already')} joined already", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
