"""Water sources and water depths in the running game, through the Wellington Bridge mod.

    python scripts/water.py list [all]            the water sources (all: released slots too)
    python scripts/water.py add x z target rate   a natural source on the ground at x z that
                                                  fills to target metres, at this rate (0-65535)
    python scripts/water.py set id target rate    change a source
    python scripts/water.py remove id [id ...]    take sources away ("all" for every one)
    python scripts/water.py place [file.json]     place the saved sources, first taking away any
                                                  source already within 500 m of one of them
                                                  (default "true scale/Wellington water sources.json")
    python scripts/water.py sample x z [x z ...]  ground, water surface and depth at points
    python scripts/water.py river [step]          depth every step metres (default 320) down
                                                  the Hutt River, with the bank heights
    python scripts/water.py flood                 count the flooded cells in the Hutt Valley
                                                  outside the river channel
    python scripts/water.py harbour               the harbour's average water level
    python scripts/water.py run | pause          run or pause the simulation (water only
                                                  flows while it runs)
    python scripts/water.py reset                 drain everything back to the sea level

Setting the water directly (mod/Handlers_WaterFill.cs, review/game_rules/opp_water.md):

    python scripts/water.py fill [keep]           fill the sea (where it joins the map edge) to
                                                  the sea level set in the game, and the Hutt
                                                  River channel to its designed surface
                                                  (water_design.py), all of it still. clear (the
                                                  default) empties everything else first
    python scripts/water.py place --pins          place the harbour sources and the river pins,
                                                  taking away the wide river sources. The pins are
                                                  designed afresh on the game's ground, as fill and
                                                  hold are; the json's are the offline design
    python scripts/water.py check [margin]        dry cells under the sea level with their
                                                  cause, and water on land outside the channel
    python scripts/water.py clamp [margin]        once: take away water more than margin
                                                  (0.3 m) over the sea or the river's design,
                                                  in the hold boxes
    python scripts/water.py hold on [seconds] [margin] | off | status
                                                  do that every seconds (4) while the game runs
    python scripts/water.py setup                 place --pins, fill, then check

Heights are in metres. The sea is at 40 m. See mod/Handlers_Water.cs for what the numbers mean.

Everything here that knows a place (the saved sources, the Hutt River and its design, the hold
boxes, the harbour box) is for the true-scale map: the Hutt River isn't on the 1.5x or 1.75x
maps at all. Those commands stop when the game holds another map (shots/other_map.json, written
by other_map.py); list, fields, add, set, remove, sample, run, pause and reset work on any map.
"""
import json
import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game  # noqa: E402
import numpy as np  # noqa: E402

ROOT = game.ROOT
SAVED = os.path.join(ROOT, "true scale", "Wellington water sources.json")


def sources(all_=False):
    return game.ok(game.send(["watersources" + (" all" if all_ else "")]))


def add(x, z, target, rate):
    return game.ok(game.send([f"wateradd {x} {z} {target} {int(rate)}"]))["source"]


def remove(ids):
    return game.ok(game.send(["waterremove " + " ".join(str(i) for i in ids)]))["removed"]


def sample(points):
    ans = game.ok(game.send(["watersample"] + [f"{x:.1f} {z:.1f}" for x, z in points]))
    return [dict(zip(ans["columns"], p)) for p in ans["points"]]


def box(x0, z0, x1, z1):
    """Water depth (m) and ground height (m) for every water cell in a box, as numpy arrays
    with row 0 at the south edge, plus the box's south-west corner."""
    import numpy as np
    ans = game.ok(game.send([f"waterbox {x0} {z0} {x1} {z1}"], timeout=60))
    nz, nx = ans["nz"], ans["nx"]
    depth = np.array(ans["depthCm"], float).reshape(nz, nx) / 100
    ground = np.array(ans["groundDm"], float).reshape(nz, nx) / 10
    return depth, ground, (ans["x0"], ans["z0"], ans["cell"])


def box_all(x0, z0, x1, z1):
    """Like box, with every ground the game keeps: ground (heightmap), block (what the water
    sees), target (what block is moving towards) and final (what is drawn)."""
    ans = game.ok(game.send([f"waterbox {x0} {z0} {x1} {z1}"], timeout=60))
    nz, nx = ans["nz"], ans["nx"]
    out = {"depth": np.array(ans["depthCm"], float).reshape(nz, nx) / 100, "x0": ans["x0"], "z0": ans["z0"]}
    for key, name in (("groundDm", "ground"), ("blockDm", "block"), ("targetDm", "target"), ("finalDm", "final")):
        if key in ans:
            out[name] = np.array(ans[key], float).reshape(nz, nx) / 10
    return out


# where the hold works: the Hutt Valley and Petone, and the SH2 shore from Ngauranga to Petone
HOLD_BOXES = [(5400, 3000, 8640, 8640), (-1200, 2000, 5400, 5600)]


def river_design(from_game=True):
    """water_design's surface for the Hutt River, on the ground the water will see in the
    game (BlockHeightTargets) where the game can tell us, else on the heightmap."""
    import river
    import water_design as wd
    frame, G = wd.ground_grid()
    if from_game:
        x0, z0, x1, z1 = HOLD_BOXES[0]
        b = box_all(x0, z0, x1, z1)
        if "target" in b:
            i0, j0 = int(round((b["x0"] + wd.HALF) / wd.CELL)), int(round((b["z0"] + wd.HALF) / wd.CELL))
            nz, nx = b["target"].shape
            G[j0:j0 + nz, i0:i0 + nx] = b["target"]
    return wd.design(G, river.profile(16, frame))


def cell_lines(cells):
    return [f"{i} {j} {v:.2f}" for i, j, v in cells]


def hold_ceilings(des):
    """The hold's ceilings, raised where a pin stands so the hold never takes away water a pin
    is putting there: at least the pin's target plus the hold's room."""
    import water_design as wd
    ceil = {(i, j): v for i, j, v in des["ceilings"]}
    for p in des["pins"]:
        k = (p["i"], p["j"])
        ceil[k] = max(ceil.get(k, 0), round(p["target"] + wd.HOLD_ROOM, 2))
    return [(i, j, v) for (i, j), v in ceil.items()]


def fill(keep=False):
    des = river_design()
    ans = game.ok(game.send([f"waterfill {'keep' if keep else 'clear'}"] + cell_lines(des["fill"]), timeout=120))
    print(f"Filled ({ans['mode']}) to the sea level {ans['level']} m: {ans['cellsUnderLevel']} cells under it, "
          f"{ans.get('enclosedSkipped', 0)} cells in hollows the sea cannot reach left dry, "
          f"{ans['designCellsRaised']} river cells raised to the design, {ans['wetCells']} wet cells; "
          f"volume {ans['volumeBeforeM3']} to {ans['volumeAfterM3']} m3. {ans['blockCellsRefreshed']} cells of the water's "
          f"ground brought up to date. Took {ans['ms']} ms ({ans['parkMs']} waiting for the water thread).")
    if ans["designCellsAboveSurface"]:
        print(f"  {ans['designCellsAboveSurface']} river cells now sit above their designed surface in the game")
    return ans


def check(margin=0.25):
    des = river_design()
    ans = game.ok(game.send([f"watercheck {margin}"] + [f"{i} {j}" for i, j in des["channel"]], timeout=120))
    print(f"Sea level {ans['seaLevel']} m, {'paused' if ans['paused'] else 'running'}, {ans['waves']} waves, "
          f"{ans['blockCellsStale']} cells where the water's ground is behind the drawn ground")
    print(f"Cells whose drawn ground is under the sea level: {ans['underSea']}, wet {ans['underSeaWet']}, "
          f"dry {ans['underSeaDry']}: stale {ans['dryStale']}, raised by a road or wall {ans['dryRaised']}, "
          f"enclosed {ans['dryEnclosed']}, not reached {ans['dryUnreached']}")
    for p in ans["dryPatches"][:20]:
        line = (f"  dry {p['cells']:5d} cells at x {p['x']:7.0f}, z {p['z']:7.0f}: {p['cause']}"
                f" (stale {p['stale']}, raised {p['raised']}, enclosed {p['enclosed']}, not reached {p['unreached']}),"
                f" lowest ground {p['lowestGround']:.2f} m")
        if "spill" in p:
            sp = p["spill"]
            line += (f"; lowest way out {sp['waterGround']:.2f} m (drawn {sp['drawnGround']:.2f} m) at x {sp['x']:.0f}, "
                     f"z {sp['z']:.0f}{', raised by a road' if sp['byRoad'] else ''}")
        print(line)
    print(f"Land more than {margin} m above the sea with water over 10 cm on it, outside the river channel "
          f"({ans['allowedCells']} cells): {ans['floodedCells']} cells")
    for p in ans["floodPatches"][:20]:
        print(f"  wet {p['cells']:5d} cells at x {p['x']:7.0f}, z {p['z']:7.0f}: deepest {p['deepest']:.2f} m, "
              f"surface up to {p['highestSurface']:.2f} m, ground from {p['lowestGround']:.2f} m")
    return ans


def hold_args(seconds, margin):
    return f"waterhold on {seconds} {margin} " + " ".join(f"{a} {b} {c} {d}" for a, b, c, d in HOLD_BOXES)


def pause(on):
    return game.ok(game.send([f"waterpause {1 if on else 0}"]))["paused"]


def river_pins(des, saved):
    """The pins as water_design places them on the game's own ground (the ground fill, check
    and hold use), compared with the ones saved in the json, which were designed offline."""
    pins = des["pins"]
    key = lambda p: (round(p["x"]), round(p["z"]))
    old = {key(p): p["target"] for p in saved.get("river_pins", {}).get("pins", [])}
    moved = sum(key(p) not in old for p in pins)
    diff = [abs(p["target"] - old[key(p)]) for p in pins if key(p) in old]
    print(f"{len(pins)} river pins on the game's ground ({len(old)} in the json): {moved} at a different cell, "
          f"targets of the rest differ from the json's by up to {max(diff, default=0):.2f} m")
    return pins


def place(path=SAVED, pins=False):
    with open(path, encoding="utf-8") as fh:
        saved = json.load(fh)
    # take away sources already near any saved one (an earlier placing, the wide Hutt River
    # sources, or one put there by hand), and leave any others alone
    clear = list(saved["sources"])
    if pins:
        # the harbour sources, and one-cell pins down the Hutt River instead of its wide sources
        rate = saved["river_pins"]["rate"]
        saved["sources"] = [s for s in saved["sources"] if not s.get("name", "").startswith("Hutt River")]
        new = [dict(name=f"Hutt River pin, {p['s']} m down", x=p["x"], z=p["z"], target=p["target"], rate=rate)
               for p in river_pins(river_design(), saved)]
        saved["sources"] += new
        clear += new
    near = saved.get("replace_within", 500)
    old = [o for o in sources()["sources"]
           if any(math.hypot(o["output"][0] - s["x"], o["output"][2] - s["z"]) < near for s in clear)]
    if old:
        print(f"Removing {remove([o['id'] for o in old])} sources within {near} m of the saved ones")
    for s in saved["sources"]:
        made = add(s["x"], s["z"], s["target"], s["rate"])
        print(f"Source {made['id']} at {s['x']:.0f}, {s['z']:.0f} ({s.get('name', '')}): "
              f"ground {made['ground']:.1f} m, fills to {made['target']:.2f} m, rate {made['outputRate']}")


def show(s):
    print(f"  {s['id']:3d}  type {s['type']}  at {s['output'][0]:.0f}, {s['output'][2]:.0f}  ground {s['ground']:.1f} m  "
          f"target {s['target']:.2f} m  rate {s['outputRate']}  flow {s['flow']}  water {s['water']}")


# commands that work on any map: they take places from the command line or none at all
ANY_MAP = {"list", "fields", "add", "set", "remove", "sample", "run", "pause", "reset"}


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd not in ANY_MAP and not (cmd == "hold" and rest[:1] in (["off"], ["status"], [])):
        # the saved sources, the river and the boxes are in the true-scale map's coordinates
        game.require_map("true scale")
    if cmd == "list":
        ans = sources(rest[:1] == ["all"])
        print(f"Sea level {ans['seaLevel']} m, {'paused' if ans['paused'] else 'running'}, "
              f"{len(ans['sources'])} sources")
        for s in ans["sources"]:
            show(s)
    elif cmd == "fields":
        print("\n".join(sources()["fields"]))
    elif cmd == "add":
        x, z, target, rate = (float(v) for v in rest[:4])
        show(add(x, z, target, rate))
    elif cmd == "set":
        show(game.ok(game.send([f"waterset {int(rest[0])} {float(rest[1])} {int(float(rest[2]))}"]))["source"])
    elif cmd == "remove":
        print(f"Removed {remove(rest)} sources")
    elif cmd == "place":
        files = [r for r in rest if r != "--pins"]
        place(files[0] if files else SAVED, pins="--pins" in rest)
    elif cmd == "fill":
        fill(keep=rest[:1] == ["keep"])
    elif cmd == "check":
        check(float(rest[0]) if rest else 0.25)
    elif cmd == "clamp":
        des = river_design()
        margin = float(rest[0]) if rest else 0.3
        for b in HOLD_BOXES:
            ans = game.ok(game.send([f"waterclamp {b[0]} {b[1]} {b[2]} {b[3]} {margin}"] + cell_lines(hold_ceilings(des)),
                                    timeout=60))
            print(f"Box {b}: {ans['cells']} cells clamped, {ans['removedM3']} m3 taken away")
    elif cmd == "hold":
        mode = rest[0] if rest else "status"
        if mode == "on":
            seconds = float(rest[1]) if len(rest) > 1 else 4
            margin = float(rest[2]) if len(rest) > 2 else 0.3
            des = river_design()
            ans = game.ok(game.send([hold_args(seconds, margin)] + cell_lines(hold_ceilings(des)), timeout=60))
        else:
            ans = game.ok(game.send([f"waterhold {mode}"]))
        print(f"Hold {'on' if ans['on'] else 'off'}: every {ans['seconds']} s, {ans['margin']} m over the sea, "
              f"{ans['boxes']} boxes, {ans['ceilings']} river ceilings; {ans['passes']} clamps so far took "
              f"{ans['removedM3']} m3 from {ans['cellsClamped']} cells")
    elif cmd == "setup":
        place(SAVED, pins=True)
        fill()
        check()
    elif cmd == "sample":
        nums = [float(v) for v in rest]
        for p in sample(list(zip(nums[::2], nums[1::2]))):
            print(f"  {p['x']:7.0f} {p['z']:7.0f}  ground {p['ground']:6.2f}  surface {p['surface']:6.2f}  "
                  f"depth {p['cellDepth']:5.2f}  flow {p['velocityX']},{p['velocityZ']}")
    elif cmd == "river":
        import river
        step = float(rest[0]) if rest else 320
        prof = river.profile(step=16)
        pick = [i for i in range(len(prof["s"])) if prof["s"][i] % step < 16]
        got = sample([(prof["x"][i], prof["z"][i]) for i in pick])
        print("     s      x      z    bed  surface  depth  lowest bank")
        for i, p in zip(pick, got):
            bank = min(prof["left"][i], prof["right"][i])
            print(f"  {prof['s'][i]:5.0f} {p['x']:6.0f} {p['z']:6.0f}  {p['ground']:5.1f}  {p['surface']:6.2f}  "
                  f"{p['cellDepth']:5.2f}  {bank:6.1f}{'  OVER' if p['surface'] > bank + 0.05 else ''}")
    elif cmd == "flood":
        import river
        report = river.flood_report(box)
        print(report)
    elif cmd == "harbour":
        d, g, _ = box(-3000, -5000, 7000, 4000)
        wet = (d > 0.05) & (g < 40)
        surf = (g + d)[wet]
        print(f"Wellington Harbour: {int(wet.sum())} wet cells, water surface {surf.mean():.2f} m on average "
              f"({np.percentile(surf, 5):.2f} to {np.percentile(surf, 95):.2f} m); the sea level is 40 m")
    elif cmd == "run":
        print("paused" if pause(False) else "running")
    elif cmd == "pause":
        print("paused" if pause(True) else "running")
    elif cmd == "reset":
        game.ok(game.send(["waterreset"]))
        print("Water reset to the sea level")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
