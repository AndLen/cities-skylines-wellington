"""Round off sharp corners in the lines before they become game pieces.

OpenStreetMap draws a bend as straight pieces meeting at points, and where a road turns a
corner the turn often happens at a single point. In the game a sharp bend at one node looks
pinched and wrong, so each corner sharper than a few degrees becomes a short curve whose radius
suits the kind of road: tight for city streets, wide for motorways and railways.

Corners inside a way are rounded, and so are joins, where exactly two ways meet end to end and
nothing else touches the point. Junctions, where three or more ways meet, are left alone. A
turn of more than MAX_TURN degrees is left as it is too: it is almost always a junction whose
other roads are not in the network, and a hairpin there would look worse.
"""
import math
import pointkey

RADIUS = {"Basic Road": 12.0, "Oneway Road": 12.0, "Medium Road": 20.0, "Large Road": 25.0, "Large Oneway": 25.0,
          "Small 4 Lane Road": 15.0, "Small 3 Lane 1 Way Road": 14.0, "Small 4 Lane 1 Way Road": 15.0, "Twoway Bus Only Expressway": 12.0,
          "HighwayRamp": 40.0, "Two Lane Highway": 150.0, "Highway": 200.0, "Four Lane Highway": 200.0,
          "Asymmetric Highway": 150.0, "Train Track": 250.0,
          # the UK motorway pieces (make_networks.py --uk-motorways, ukmotorway.py)
          "UK Motorway 24": 200.0, "UK Motorway 30": 200.0, "UK Motorway 36": 200.0,
          "UK Carriageway 1": 150.0, "UK Carriageway 2": 150.0, "UK Carriageway 3": 200.0,
          "UK Slip Road 1": 40.0, "UK Slip Road 2": 40.0, "UK Slip Road 3": 40.0}
MIN_TURN = 4.0      # degrees; gentler corners are left alone
MAX_TURN = 120.0
SHARE = 0.45        # a curve uses at most this share of each straight piece beside the corner
STEP_DEG = 8.0      # one point on the curve per this many degrees of turn

key = pointkey.key


def _unit(a, b):
    dx, dz = b[0] - a[0], b[1] - a[1]
    L = math.hypot(dx, dz)
    return (dx / L, dz / L, L) if L > 1e-9 else (0.0, 0.0, 0.0)


def _curve(prev, V, nxt, radius):
    """Points replacing corner V between prev and nxt, or None to leave it."""
    ux, uz, la = _unit(prev, V)
    vx, vz, lb = _unit(V, nxt)
    if la == 0 or lb == 0:
        return None
    turn = math.degrees(math.acos(max(-1.0, min(1.0, ux * vx + uz * vz))))
    if turn < MIN_TURN or turn > MAX_TURN:
        return None
    d = min(radius * math.tan(math.radians(turn) / 2), SHARE * la, SHARE * lb)
    if d < 0.5:
        return None
    T1 = (V[0] - ux * d, V[1] - uz * d)
    T2 = (V[0] + vx * d, V[1] + vz * d)
    n = max(2, int(math.ceil(turn / STEP_DEG)))
    out = []
    for k in range(n + 1):
        t = k / n
        out.append(((1 - t) ** 2 * T1[0] + 2 * (1 - t) * t * V[0] + t ** 2 * T2[0],
                    (1 - t) ** 2 * T1[1] + 2 * (1 - t) * t * V[1] + t ** 2 * T2[1]))
    return out


def fillet(ways):
    touch, ends = {}, {}
    for i, w in enumerate(ways):
        for k, p in enumerate(w["pts"]):
            touch.setdefault(key(p), set()).add(i)
            if k in (0, len(w["pts"]) - 1):
                ends.setdefault(key(p), []).append((i, k == 0))
    rounded = 0
    # corners inside each way
    for i, w in enumerate(ways):
        R = RADIUS.get(w["kind"], 15.0)
        P = w["pts"]
        if len(P) < 3:
            continue
        out = [P[0]]
        for k in range(1, len(P) - 1):
            c = None if len(touch[key(P[k])]) > 1 else _curve(P[k - 1], P[k], P[k + 1], R)
            if c:
                out.extend(c); rounded += 1
            else:
                out.append(P[k])
        out.append(P[-1])
        w["pts"] = out
    # joins: two ways meeting end to end and nothing else at the point
    for k_, e in ends.items():
        if len(e) != 2 or len(touch[k_]) != 2 or e[0][0] == e[1][0]:
            continue
        (i, i_start), (j, j_start) = e
        wi, wj = ways[i], ways[j]
        if len(wi["pts"]) < 2 or len(wj["pts"]) < 2:
            continue
        # orient so the line runs along i into the join and on along j
        Pi = wi["pts"][::-1] if i_start else wi["pts"]
        Pj = wj["pts"] if j_start else wj["pts"][::-1]
        R = min(RADIUS.get(wi["kind"], 15.0), RADIUS.get(wj["kind"], 15.0))
        c = _curve(Pi[-2], Pi[-1], Pj[1], R)
        if not c:
            continue
        mid = len(c) // 2
        Pi = Pi[:-1] + c[:mid + 1]
        Pj = c[mid:] + Pj[1:]
        wi["pts"] = Pi[::-1] if i_start else Pi
        wj["pts"] = Pj if j_start else Pj[::-1]
        rounded += 1
    print(f"  rounded {rounded} sharp corners into curves")
    return ways
