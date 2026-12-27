"""Long sections of every tunnel, with the aerial photo of each portal (tunnels.py --plot).

Each picture in shots/tunnels/ has, along the line and 150 m beyond each end:
  black (thick)  the real road or rail surface (structure.json, from LINZ's LiDAR; in a tunnel a
                 straight line between the approaches)
  grey           the land before: the heightmap without the cuttings, as the build reads it
  brown          the land after: the roads heightmap with the cuttings dug (cuttings.py)
  green dashed   the land the game will make over the pieces: a slope levels it to the road plus
                 12.5 m at its deep end falling to the road at its open end, a tunnel heaps it to
                 7.5 m over the road where it is lower, a ground piece flattens it to the road
  red            the road as built now: orange over slope pieces, purple dashed in tunnel pieces
  pink           the road as built before (--before), and light blue the land the game showed
                 with that build (shots/terrain_good.npz, measured in the game), where available
  vertical lines the real portals (purple) and each slope's open end and mouth (orange)
and under it the aerial photo of each real portal (300 m across) with the build drawn on.
"""
import os

import numpy as np
from PIL import Image, ImageDraw
from scipy.spatial import cKDTree

import check_net as cn
import shrink_shots
import tunnels as tu

W, H, M = 1600, 460, 60
SLOPE_TOP, TUNNEL_TOP = tu.SLOPE_TOP, tu.TUNNEL_TOP
EXTEND = 150.0


def extend(net, run, start):
    """Points (x, y, z) of the built line carrying on from one end of a tunnel run, outward, up to
    EXTEND metres, following at each node the piece that runs most nearly straight on."""
    nodes = run["nodes"]
    segs = net["segments"]
    at = {}
    for s in segs:
        at.setdefault(s["a"], []).append(s)
        at.setdefault(s["b"], []).append(s)
    s0, fwd0 = run["segs"][0] if start else run["segs"][-1]
    node = (s0["a"] if fwd0 else s0["b"]) if start else (s0["b"] if fwd0 else s0["a"])
    b = np.array(s0["bez"])
    if not fwd0:
        b = b[::-1]
    d = (b[0] - b[1]) if start else (b[3] - b[2])
    used = {s["id"] for s, _ in run["segs"]}
    out, L = [], 0.0
    while L < EXTEND:
        best = None
        for s in at.get(node, []):
            if s["id"] in used:
                continue
            bb = np.array(s["bez"]) if s["a"] == node else np.array(s["bez"])[::-1]
            v = bb[1] - bb[0]
            c = float(np.dot(v[[0, 2]], d[[0, 2]]) / ((np.linalg.norm(v[[0, 2]]) * np.linalg.norm(d[[0, 2]])) or 1))
            if best is None or c > best[0]:
                best = (c, s, bb)
        if best is None or best[0] < 0.3:
            break
        _, s, bb = best
        used.add(s["id"])
        P = cn.bezier(bb.tolist(), 17)
        out += list(P[1:])
        L += float(np.sum(np.hypot(np.diff(P[:, 0]), np.diff(P[:, 2]))))
        node = s["b"] if s["a"] == node else s["a"]
        d = bb[3] - bb[2]
    return out


def game_line(run):
    """The land the game will make along the run: arrays matching tunnels.describe's samples."""
    out = []
    for s, fwd in run["segs"]:
        t = np.linspace(0, 1, 17)
        b = np.array(s["bez"])
        P = cn.bezier(b.tolist(), 17)
        k = cn.kind_of(s["prefab"])
        if k == "slope":
            g = P[:, 1] + SLOPE_TOP * (1 - t)      # t from the start node
        elif k == "tunnel":
            g = P[:, 1] + TUNNEL_TOP               # a floor: the land is at least this
        else:
            g = P[:, 1]
        out += list(g if fwd else g[::-1])
    return np.array(out)


def samples_tree(net, mode):
    xs, ys = [], []
    for s in net["segments"]:
        if ("Train" in s["prefab"]) != (mode == "rail"):
            continue
        P = cn.bezier(s["bez"], 9)
        xs += [(p[0], p[2]) for p in P]
        ys += [p[1] for p in P]
    return (cKDTree(np.array(xs)), np.array(ys)) if xs else None


def nearest(tree, X, Z, within, near_y=None):
    """Heights of the nearest samples within `within` metres. With near_y, of the eight nearest
    within reach the one closest in height to near_y: a road crossing over or under the line
    (the streets over a tunnel) is then not mistaken for it."""
    if tree is None:
        return np.full(len(X), np.nan)
    if near_y is None:
        d, i = tree[0].query(np.c_[X, Z])
        return np.where(d <= within, tree[1][i], np.nan)
    d, i = tree[0].query(np.c_[X, Z], k=8)
    h = np.where(d <= within, tree[1][np.minimum(i, len(tree[1]) - 1)], np.nan)
    k = np.nanargmin(np.where(np.isfinite(h), np.abs(h - near_y[:, None]), np.inf), axis=1)
    return h[np.arange(len(X)), k]


def plot_all(rows, G_after, G_natural, ways, before=None, game_ground=None, outdir=tu.OUTDIR, net=None, runs=None):
    import aerial
    os.makedirs(outdir, exist_ok=True)
    G_before = np.maximum(G_after, G_natural)
    real = {}
    for mode in ("road", "rail"):
        xs, ys = [], []
        for w in ways:
            if w["mode"] == mode:
                xs += list(zip(w["x"], w["z"])); ys += list(w["surface"])
        real[mode] = (cKDTree(np.array(xs)), np.array(ys)) if xs else None
    btrees = {m: samples_tree(before[0], m) for m in ("road", "rail")} if before else {}
    for n, (r, run) in enumerate(zip(rows, runs)):
        mode = "rail" if "Train" in r["prefab"] else "road"
        pre = extend(net, run, True)[::-1]
        post = extend(net, run, False)
        X = np.concatenate([[p[0] for p in pre], r["x"], [p[0] for p in post]])
        Z = np.concatenate([[p[2] for p in pre], r["z"], [p[2] for p in post]])
        Y = np.concatenate([[p[1] for p in pre], r["y"], [p[1] for p in post]])
        gl = np.concatenate([[p[1] for p in pre], game_line(run), [p[1] for p in post]])
        kind = np.concatenate([["ground"] * len(pre), r["kind"], ["ground"] * len(post)])
        s = np.concatenate([[0.0], np.cumsum(np.hypot(np.diff(X), np.diff(Z)))])
        s0 = s[len(pre)] if len(pre) else 0.0
        s = s - s0
        before_ground = tu.sample(G_before, X, Z)
        after_ground = tu.sample(G_after, X, Z)
        game_after = np.where(kind == "tunnel", np.maximum(after_ground, gl), np.where(kind == "slope", gl, Y))
        game_after = np.where(kind == "ground", np.where(after_ground > Y + 0.3, Y, after_ground), game_after)
        R = nearest(real[mode], X, Z, 6.0, Y)
        series = [(before_ground, (150, 150, 150), 2, False), (after_ground, (150, 90, 30), 2, False),
                  (R, (0, 0, 0), 3, False)]
        if game_ground is not None:
            series.append((tu.sample(game_ground, X, Z), (120, 180, 255), 2, False))
        if before:
            series.append((nearest(btrees[mode], X, Z, 8.0, Y), (255, 150, 170), 2, False))
        series.append((game_after, (0, 150, 0), 2, True))
        img = Image.new("RGB", (W, H), (255, 255, 255))
        dr = ImageDraw.Draw(img)
        vals = np.concatenate([v[np.isfinite(v)] for v, *_ in series] + [Y])
        lo, hi = np.floor(vals.min() - 3), np.ceil(vals.max() + 3)
        Xp = lambda sv: M + (sv - s[0]) / max(s[-1] - s[0], 1) * (W - M - 20)
        Yp = lambda v: 40 + (hi - v) / (hi - lo) * (H - 90)
        dr.rectangle([M, 40, W - 20, H - 50], outline=(200, 200, 200))
        step = 5 if hi - lo < 80 else 10 if hi - lo < 200 else 25
        for g in np.arange(np.ceil(lo / step) * step, hi + 0.1, step):
            dr.line([(M, Yp(g)), (W - 20, Yp(g))], fill=(235, 235, 235))
            dr.text((8, Yp(g) - 6), f"{g:.0f}", fill=(90, 90, 90))
        tick = 50 if s[-1] - s[0] < 1200 else 250
        for g in range(int(np.ceil(s[0] / tick)) * tick, int(s[-1]) + 1, tick):
            dr.line([(Xp(g), H - 50), (Xp(g), H - 45)], fill=(90, 90, 90))
            dr.text((Xp(g) - 10, H - 42), f"{g}", fill=(90, 90, 90))
        for v, col, wd, dash in series:
            pts = [(Xp(a), Yp(b)) for a, b in zip(s, v) if np.isfinite(b)]
            for k in range(len(pts) - 1):
                if dash and k % 4 >= 2:
                    continue
                dr.line([pts[k], pts[k + 1]], fill=col, width=wd)
        for k in range(len(s) - 1):
            col = {"slope": (255, 140, 0), "tunnel": (150, 0, 200)}.get(kind[k], (220, 20, 20))
            if kind[k] == "tunnel" and k % 4 >= 2:
                continue
            dr.line([(Xp(s[k]), Yp(Y[k])), (Xp(s[k + 1]), Yp(Y[k + 1]))], fill=col, width=3)
        # the real portals and the slope ends
        for p in r["real"]:
            k = int(np.argmin(np.hypot(X - p["x"], Z - p["z"])))
            dr.line([(Xp(s[k]), 40), (Xp(s[k]), H - 50)], fill=(150, 0, 200), width=1)
            dr.text((Xp(s[k]) + 3, 42), "real portal", fill=(150, 0, 200))
        for k in range(1, len(kind)):
            if kind[k] != kind[k - 1] and "slope" in (kind[k], kind[k - 1]):
                dr.line([(Xp(s[k]), Yp(hi) + 15), (Xp(s[k]), H - 50)], fill=(255, 140, 0), width=1)
        title = (f"{r['name']} ({r['prefab']}): {r['tunnel_len']:.0f} m of tunnel pieces, {len(r['slopes'])} slopes. "
                 f"black real surface, grey land before, brown land after the cuttings, green dashed the land the game will make, "
                 f"red/orange/purple the build" + (", pink the build before, light blue the game's land with it" if before else ""))
        dr.text((M, 8), title[:230], fill=(0, 0, 0))
        dr.text((M, 22), title[230:], fill=(0, 0, 0))
        # aerial photos of each real portal (or the run's ends)
        spots = [(p["x"], p["z"]) for p in r["real"]] or [(r["x"][0], r["z"][0]), (r["x"][-1], r["z"][-1])]
        tiles = []
        for x, z in spots[:2]:
            try:
                tiles.append(aerial.make(x, z, 300.0, 19, net=True, heights=True, verbose=False,
                                         title=f"portal x {x:.0f}, z {z:.0f}").resize((W // 2, W // 2)))
            except Exception as e:  # noqa: BLE001
                t = Image.new("RGB", (W // 2, W // 2), (60, 60, 60))
                ImageDraw.Draw(t).text((20, 20), f"no photo: {e}", fill=(255, 255, 255))
                tiles.append(t)
        out = Image.new("RGB", (W, H + W // 2), (255, 255, 255))
        out.paste(img, (0, 0))
        for k, t in enumerate(tiles):
            out.paste(t, (k * W // 2, H))
        name = "".join(c if c.isalnum() else "_" for c in r["name"].split(" (")[0])[:40]
        path = os.path.join(outdir, f"{n:02d}_{name}.jpg")
        path = shrink_shots.save_agent(out, path)
        print(f"  wrote {os.path.relpath(path, tu.ROOT)}")
