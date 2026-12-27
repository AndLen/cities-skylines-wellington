"""Put a new heightmap into the running game without re-importing it in the Map Editor.

    python scripts/push_terrain.py NEW.png OLD.png [--force]

OLD.png is the heightmap the game's terrain came from. Each cell takes NEW.png's height only
where the game still has OLD.png's height there, so anything reshaped in the editor since is
kept; with --force every cell takes NEW.png's height, a fresh start. Roads and water stay where they are; rebuild the roads afterwards (cycle.py) so they sit
on the new ground. Uses the mod's terrainimport command, which hands the result to the game's own
heightmap import (TerrainManager.SetRawHeightMap) so the ground the game shows is rebuilt too.
It also deletes cycle.py's record of the built network (shots/built), so the next cycle.py
--box stops and asks for a full cycle: roads on new ground must all be rebuilt.
"""
import os
import sys

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game


def to_raw(png, path):
    H = np.asarray(Image.open(png)).astype("<u2")
    H[::-1].tofile(path)            # the game's rows run south to north


def main(argv):
    force = "--force" in argv
    argv = [a for a in argv if a != "--force"]
    if len(argv) != 2:
        raise SystemExit(__doc__)
    folder = os.path.dirname(game.INBOX)
    new_raw, old_raw = os.path.join(folder, "terrain_new.raw"), os.path.join(folder, "terrain_old.raw")
    to_raw(argv[0], new_raw)
    to_raw(argv[1], old_raw)
    # the roads must be rebuilt in full on new ground, so a box rebuild must not trust the record
    game.forget_built("new terrain")
    ans = game.send(["terrainimport", new_raw, old_raw] + (["force"] if force else []), timeout=300)
    if not ans.get("ok"):
        raise SystemExit(f"the game said: {ans}")
    print(f"{ans['changed']} cells changed; {ans['kept_edited']} cells kept because they were edited in the game")


if __name__ == "__main__":
    main(sys.argv[1:])
