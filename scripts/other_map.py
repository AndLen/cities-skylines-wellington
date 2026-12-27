"""Put the 1.5x or 1.75x map into the running game for a look, and put the true-scale map back.

    python scripts/other_map.py 1.75x            save the true-scale state, push this map's land,
                                                 swap in its network, check it and take survey shots
    python scripts/other_map.py 1.5x
    python scripts/other_map.py --restore        the true-scale land and network back

The game must be in the Map Editor with the true-scale map loaded. Before the first switch the
script saves the map through the mod (game.py save, as "Wellington before other maps") and keeps
the game's raw land in shots/terrain_true_scale.raw.npy; --restore pushes that land back and
rebuilds the true-scale network with cycle.py --no-build. Trees, paint and water sources are left
alone, so on another map they stand where Wellington's were: look at roads and land only.

Writes shots/<map>/: check.txt and check.json (check_net on the game's own network), grid_NN.png
(an overview of each part of the map that has land) and fault_NN.png (the worst places check_net
found), and game_heightmap.png, the record of the land pushed, for gate.py --map. The game is
given a city's fine ground on all 81 tiles first (game.py detailpatch all), as gate.py does, so
the shots show the ground as a city would.

shots/other_map.json says which map the game holds. It is written before the network is cleared,
so a run that fails part way still knows the game no longer has the true-scale map and won't save
over "Wellington before other maps" or the kept land. cycle.py and gate.py refuse to run on a
map other than the one it names.
"""
import json
import os
import shutil
import subprocess
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cycle
import game
import maps

ROOT = game.ROOT
PY = sys.executable
MAPS = [m for m in maps.NAMES if m != maps.TRUE]
TRUE_LAND = maps.get(maps.TRUE).land
SAVED_RAW = os.path.join(game.SHOTS, "terrain_true_scale.raw.npy")
STATE = game.OTHER_MAP      # which map the game has now
SAVE_NAME = "Wellington before other maps"
GRID, FAULTS = 4, 12


def run(*args):
    subprocess.run([PY, "-I"] + [os.path.join(ROOT, "scripts", args[0])] + list(args[1:]), cwd=ROOT, check=True)


def step(msg):
    print(f"== {msg}", flush=True)


def current():
    return game.map_in_game()


def push(png, force=True):
    run("push_terrain.py", png, TRUE_LAND, *(["--force"] if force else []))


def show(name):
    m = maps.get(name)
    land, files = m.land, m.files
    out = os.path.join(game.SHOTS, name)
    os.makedirs(out, exist_ok=True)
    game.ok(game.send(["fps 5"]))
    # the user plays the map as a city, with the fine ground on every bought tile (gate.py does
    # the same); the Map Editor has none and the game forgets it on every load
    step("turning on a city's fine ground for all 81 tiles")
    game.ok(game.send(["detailpatch all"], timeout=600))
    if current() == "true scale":
        step(f"saving the map as \"{SAVE_NAME}\" and keeping the game's land")
        print("  " + json.dumps(game.ok(game.send(["save overwrite " + SAVE_NAME], timeout=330)))[:200])
        raw = game.terraindump("raw")
        if raw is None:
            raise SystemExit("the game gave no raw land; nothing changed")
        np.save(SAVED_RAW, raw)
    was = current()
    # from the clear on, the game no longer holds the map it had: say so first, so a run that
    # fails part way doesn't take the game for the true-scale map next time
    with open(STATE, "w", encoding="utf-8") as fh:
        json.dump({"map": name}, fh)
    step(f"clearing the network ({was})")
    ans = game.ok(game.send(["clear " + "|".join(cycle.pieces(files))], timeout=180))
    print(f"  removed {ans['segments']} segments")
    step(f"pushing the {name} land")
    push(land)
    shutil.copyfile(land, os.path.join(out, "game_heightmap.png"))     # gate.py --map's record
    for f in files:
        step(f"building {os.path.basename(f)}")
        ans = game.ok(game.send(game.build_lines(f), timeout=300))
        print(f"  made {ans['nodes']} nodes and {ans['segments']} segments, {ans['errorCount']} errors")
        for e in ans["errors"][:10]:
            print("    " + e)
    game.forget_built(f"the {name} map")
    step("dumping and checking the game's network")
    dump = os.path.join(out, "dump.json")
    run("game.py", "dump", dump)
    checked = os.path.join(out, "check.json")
    if os.path.exists(checked):
        os.remove(checked)
    with open(os.path.join(out, "check.txt"), "w", encoding="utf-8") as fh:
        subprocess.run([PY, "-I", os.path.join(ROOT, "scripts", "check_net.py"), dump, "--map", name,
                        "--heightmap", land, "--out", checked], cwd=ROOT, stdout=fh, check=True)
    print(open(os.path.join(out, "check.txt"), encoding="utf-8").readline().strip())
    step("survey shots")
    H = np.asarray(Image.open(land)).astype(float) / 64.0
    span = 17280.0 / GRID
    n = 0
    for gj in range(GRID):
        for gi in range(GRID):
            x0, z1 = -8640 + gi * span, 8640 - gj * span
            r0, c0 = int(gj * H.shape[0] / GRID), int(gi * H.shape[1] / GRID)
            block = H[r0:r0 + H.shape[0] // GRID, c0:c0 + H.shape[1] // GRID]
            if (block > 40.5).mean() < 0.1:
                continue        # mostly sea
            n += 1
            print(f"  [{n}] grid ({gi}, {gj})", flush=True)
            p = game.shot(x0 + span / 2, z1 - span / 2, span * 1.1, 0, 70)
            os.replace(p, os.path.join(out, f"grid_{n:02d}" + os.path.splitext(p)[1]))
    probs = json.load(open(checked, encoding="utf-8"))
    for k, p in enumerate(probs[:FAULTS], 1):
        print(f"  [{k}/{min(FAULTS, len(probs))}] {p['type']} at {p['x']:.0f}, {p['z']:.0f}", flush=True)
        q = game.shot(p["x"], p["z"], 250, 0, 55)
        os.replace(q, os.path.join(out, f"fault_{k:02d}_{p['type']}" + os.path.splitext(q)[1]))
    step(f"done: shots and check.txt in {os.path.relpath(out, ROOT)}")


def restore():
    if current() == "true scale":
        print("the game already has the true-scale map")
        return
    if not os.path.exists(SAVED_RAW):
        raise SystemExit("no saved land; reload the saved map in the editor instead")
    name = current()
    files = maps.get(name).files
    step(f"clearing the {name} network")
    ans = game.ok(game.send(["clear " + "|".join(cycle.pieces(files))], timeout=180))
    print(f"  removed {ans['segments']} segments")
    step("pushing the saved true-scale land back")
    raw = np.load(SAVED_RAW)        # metres, south row first, as game.terraindump gives it
    tmp = os.path.join(game.SHOTS, "terrain_true_scale.png")
    Image.fromarray(np.round(raw * 64.0).clip(0, 65535).astype(np.uint16)[::-1]).save(tmp)
    push(tmp)
    os.remove(STATE)
    step("rebuilding the true-scale network")
    run("cycle.py", "--no-build")


def main(argv):
    if argv == ["--restore"]:
        restore()
    elif len(argv) == 1 and argv[0] in MAPS:
        show(argv[0])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
