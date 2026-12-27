"""Switch mods off for making maps, and back on afterwards (the game must be at the main menu).

    python scripts/mods_on.py --only-bridge        everything off but the bridge
    python scripts/mods_on.py --also ID_OR_CLASS   the same, with one more on (part of its class or id)
    python scripts/mods_on.py --restore FILE       as FILE (the answer of game.py plugins) has them

It takes effect when the game next starts, so it ends by saying to restart (restart_game.py).
"""
import argparse, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game


def listed(ans):
    return next(v for v in ans.values() if isinstance(v, list))


ap = argparse.ArgumentParser()
ap.add_argument("--only-bridge", action="store_true")
ap.add_argument("--also", action="append", default=[])
ap.add_argument("--restore")
a = ap.parse_args()
now = listed(game.ok(game.send(["plugins"])))
if a.restore:
    want = {p["path"]: p["on"] for p in listed(json.load(open(a.restore, encoding="utf-8-sig")))}
elif a.only_bridge or a.also:
    want = {p["path"]: any(w in p["id"] + " " + p["class"] for w in ["WellingtonBridge"] + a.also) for p in now}
else:
    raise SystemExit(__doc__)
n = 0
for p in now:
    on = want.get(p["path"], p["on"])
    if on != p["on"]:
        key = p["id"] if p["id"].isdigit() and int(p["id"]) < 2 ** 63 else p["name"]
        r = game.send([f"pluginenable {key} {int(on)}"])
        print(f"  {p['class']}: {'on' if on else 'off'}" + ("" if r.get("ok") else f"  FAILED {r.get('error')}"), flush=True)
        n += 1
print(f"{n} changed; restart the game for it to take effect")
