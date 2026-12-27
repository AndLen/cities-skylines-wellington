"""Lay out a motorway fork where OpenStreetMap splits the carriageway long before the road does.

North of Kaiwharawhara SH1's four northbound lanes are one carriageway until they part for the
Ngauranga Gorge and the Hutt. OpenStreetMap ends the four-lane way 400 m earlier, at (-871, 2211),
and draws SH1 and SH2 from there as two two-lane ways 8 to 15 m apart, where the lane markings
begin. Beside them run SH2 southbound and, 9.5 m from it, SH1 southbound off its flyover, which
OpenStreetMap joins at (-936, 2152): four two-lane lines in 27 m, where the game's pieces need
52 m. separate.py spreads each mainline away from its nearest neighbour only, so the two middle
lines (SH2 northbound and SH2 southbound) ended up on top of each other, fix_crossings put the
northbound one on a 400 m bridge over the other, and the game drew one wide slab with a wedge in
it (survey places 94 and 95).

late_forks() runs before make_room. For each fork in FORKS it builds the two arms as the one
carriageway they really are, along the middle of the two, from the point where OpenStreetMap
parts them to RUN metres short of where the shorter arm ends (here, where SH1 and SH2 northbound
each go onto their own bridge, and where SH1 southbound comes off its flyover). From the new
fork each arm runs straight to its own line at that end, the two ends set APART metres apart, so
they leave each other at about 18 degrees (the angle gores.py uses) and the game's cut at the
fork is shorter than the arms. The arms are marked ("fork") so separate._widen doesn't spread
them apart as well.

Only the listed forks are touched; every other one is left as it was.
"""
import math

import separate as sep

# trunk: the way that ends (or, with merge, begins) at the fork OpenStreetMap drew; arms: the two
# ways that leave it (or, with merge, arrive); piece: the game piece for the stretch the arms
# share, when it isn't the trunk's own; bank: the arms that are on the ground right up to their
# ends, so separate.fix_crossings doesn't carry the bridges beyond back along them (as elevated
# pieces they skimmed the bank, and the game digs 1.5 m under an elevated deck)
FORKS = [
    # SH1 northbound into SH1 and SH2. Each arm runs on a bank to its bridge's abutment
    # (embankment.py raises the heightmap's cells there to the real road)
    dict(trunk=158306216, arms=(5182519, 5368056), bank=(5182519, 5368056)),
    # SH1 and SH2 southbound into SH1. SH2's arm comes off its bridge onto the same bank
    dict(trunk=5184893, arms=(118891049, 121054836), merge=True, piece="Four Lane Highway", bank=(121054836,)),
]
RUN = 60.0      # the fork is this far short of the shorter arm's end
APART = 20.0    # and the arms' ends there are set at least this far apart: two Two Lane Highways
                # are 16 m wide and the game cuts both back to where their edges part, 16 / sin of
                # the angle between them, which at 20 m in 60 is 51 m, shorter than the arms and
                # under check_net's 70 m. The two forks and their arms' ends are all in one 250 m
                # square, which therefore winds about 85 degrees more than OpenStreetMap's nearly
                # parallel lines did (compare_builds.WINDING_ACCEPTED)
EASE = 40.0     # the longer arm is back on its own line this far past that point
STEP = 10.0     # spacing of the points along the shared stretch

key = sep.key


def _arc(pts):
    out = [0.0]
    for a, b in zip(pts[:-1], pts[1:]):
        out.append(out[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
    return out


def _foot(pts, arc, p):
    """(distance from p to the polyline pts, arc length of its foot)."""
    best = (math.inf, 0.0)
    for k, (a, b) in enumerate(zip(pts[:-1], pts[1:])):
        dx, dz = b[0] - a[0], b[1] - a[1]
        L2 = dx * dx + dz * dz
        t = 0.0 if L2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dz) / L2))
        d = math.hypot(p[0] - a[0] - t * dx, p[1] - a[1] - t * dz)
        if d < best[0]:
            best = (d, arc[k] + t * math.sqrt(L2))
    return best


def late_forks(ways, forks=None, log=print):
    forks = FORKS if forks is None else forks
    for f in forks:
        by, touch = {}, {}
        for w in ways:
            by.setdefault(w.get("osm"), []).append(w)
            for p in w["pts"]:
                touch.setdefault(key(p), []).append(w)
        name = f"fork of way {f['trunk']}"
        got = [by.get(i, []) for i in (f["trunk"],) + tuple(f["arms"])]
        if any(len(g) != 1 for g in got):
            log(f"   {name}: its ways are not all here once each, left alone")
            continue
        trunk, a, b = (g[0] for g in got)
        merge = bool(f.get("merge"))
        # the arms as lines leaving the old fork O, the shorter one first
        A, B = (w["pts"][::-1] if merge else list(w["pts"]) for w in (a, b))
        O = trunk["pts"][0] if merge else trunk["pts"][-1]
        if key(A[0]) != key(O) or key(B[0]) != key(O) or len(touch[key(O)]) != 3:
            log(f"   {name}: the arms don't meet the trunk's end alone, left alone")
            continue
        if _arc(A)[-1] > _arc(B)[-1]:
            a, b, A, B = b, a, B, A
        arcA, arcB = _arc(A), _arc(B)
        LA = arcA[-1]
        if any(w["bridge"] or w["tunnel"] for w in (a, b)) or LA < RUN + 2 * STEP:
            log(f"   {name}: an arm is a bridge or a tunnel, or too short, left alone")
            continue
        # where the longer arm passes the shorter one's end
        gap, sB = _foot(B, arcB, A[-1])
        if arcB[-1] - sB < 15.0:
            sB = arcB[-1]
        if any(len(touch[key(p)]) > 1 for p in A[1:-1]) or any(
                len(touch[key(p)]) > 1 for p, s in zip(B[1:], arcB[1:]) if s < min(sB + EASE, arcB[-1] - 0.01)):
            log(f"   {name}: an arm has a junction on the stretch, left alone")
            continue
        # the middle of the two arms, from O to the new fork
        sF = LA - RUN
        n = max(2, int(round(sF / STEP)))
        mid = []
        for k in range(1, n + 1):
            p = sep._at(A, sF * k / n)
            q = sep._at(B, _foot(B, arcB, p)[1])
            mid.append(((p[0] + q[0]) / 2, (p[1] + q[1]) / 2))
        F = mid[-1]
        # the arms' ends at the shorter one's end, moved apart if they are closer than APART
        EA, EB = A[-1], sep._at(B, sB)
        d = math.hypot(EA[0] - EB[0], EA[1] - EB[1])
        out = max(0.0, (APART - d) / 2)
        u = ((EA[0] - EB[0]) / d, (EA[1] - EB[1]) / d)
        EA2 = (EA[0] + out * u[0], EA[1] + out * u[1])
        EB2 = (EB[0] - out * u[0], EB[1] - out * u[1])
        # the ways that carry on from the arms' ends move with them
        for old, new in ((EA, EA2), (EB, EB2)):
            for w in touch.get(key(old), []):
                w["pts"] = [new if key(p) == key(old) else p for p in w["pts"]]
        newA = [F, EA2]
        newB = [F, EB2] + [p for p, s in zip(B, arcB) if s > sB + EASE]
        if sB < arcB[-1] and key(newB[-1]) != key(B[-1]):
            newB.append(B[-1])
        a["pts"] = newA[::-1] if merge else newA
        b["pts"] = newB[::-1] if merge else newB
        a["fork"] = b["fork"] = f["trunk"]
        for w in (a, b):
            if w.get("osm") in f.get("bank", ()):
                w["bank"] = True
        shared = [O] + mid
        piece = f.get("piece")
        if piece is None or piece == trunk["kind"]:
            trunk["pts"] = (shared[::-1] + trunk["pts"][1:]) if merge else (trunk["pts"][:-1] + shared)
        else:
            new = dict(b)
            new.pop("fork", None)
            new.update(kind=piece, pts=shared[::-1] if merge else shared, bridge=False, tunnel=False)
            ways.append(new)
        log(f"   {name} moved {sF:.0f} m along, to ({F[0]:.0f}, {F[1]:.0f}); its arms' ends {d:.0f} m apart"
            + (f", set {APART:.0f} m apart" if out else ""))
    return ways
