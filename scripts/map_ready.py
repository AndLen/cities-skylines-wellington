"""Get saved maps ready for the Workshop (27 December 2026). Uploads nothing.

    python scripts/map_ready.py --map 1.5x --versions residential --no-save     try one, save nothing
    python scripts/map_ready.py --map 1.5x                                      all five versions

For each version: opens "Wellington <map> <version> (12 Dec final)" in the Map Editor and
  1. swaps the ship and aeroplane paths' pieces at the map edge for the game's connection pieces,
     which bring the outside connection (13 December: the plain pieces bring none);
  2. joins the aeroplane path to both runway ends, where it passes them;
  3. gives two-lane streets their real third or fourth lane (check_lanes.py --fix);
  4. sets the starting square on the CBD (starttile);
  5. checks the sea, dumps the network and runs check_net and check_routes, into
     shots/workshop/<map> <version>/, beside the counts of the last in-game check;
  6. takes the preview picture (644 x 360) and saves the map under a new name with Publish ticked
     (mapsave), so the game's New Game list shows it.
Bare has no harbour, airport or streets, so 1 to 3 find nothing to do there. The game must be at the
main menu or in the Map Editor with only the bridge mod on (scripts/mods_on.py --only-bridge). Each map is opened in the same session.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game
import maps

ROOT = game.ROOT
VERSIONS = ["residential", "tertiary", "secondary", "primary", "bare"]
SHOWN = {"residential": "all streets", "tertiary": "tertiary roads", "secondary": "secondary roads",
         "primary": "primary roads", "bare": "rail only"}
START = {"1.5x": (2, 3)}                         # Lambton Quay and the waterfront
ROADS = (3960, 8480, 330, 0, 45)                      # the bare map's road stubs at the north edge
# SH2 southbound's nodes at 1.5x, moved 2.5 m off the northbound side: Highway is wider than the
# Two Lane Highway it replaces, and the two decks pressed 1.1 m into each other
APART = [(4052.7, 8558.6), (4031.4, 8540.4), (3976.2, 8493.4), (3920.9, 8447.1), (3878.9, 8411.7), (3872.1, 8406.0)]
VIEW = {"1.5x": (300, 2600, 1600, 215, 10)}      # x, z, distance, yaw, pitch of the preview picture
EDGE = 8600.0
SWAP = {"Ship Path": "Ship Connection Path", "Airplane Path": "Airplane Connection Path"}


def say(line):
    """To the terminal, and to shots/workshop/run.log for reading afterwards."""
    print(line, flush=True)
    with open(os.path.join(game.SHOTS, "workshop", "run.log"), "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def py(name, *args, out=None):
    cmd = [sys.executable, "-I", os.path.join(ROOT, "scripts", name)] + list(args)
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            return subprocess.run(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT).returncode
    return subprocess.run(cmd, cwd=ROOT).returncode


def dump(path):
    if py("game.py", "dump", path):
        raise RuntimeError("the dump failed")
    return json.load(open(path, encoding="utf-8-sig"))


def swap_edges(d):
    n = 0
    for s in d["segments"]:
        if s["prefab"] in SWAP and any(max(abs(p[0]), abs(p[2])) > EDGE for p in (s["bez"][0], s["bez"][3])):
            r = game.ok(game.send([f"netinfoset {s['id']} {SWAP[s['prefab']]}"]))
            made = [x["building"] for x in r["nodes"] if x["outside"]]
            say(f"  {s['prefab']} {s['id']} at the edge is now {r['now']}, connection building {made}")
            if not made or not all(made):
                raise RuntimeError("no outside connection was made")
            n += 1
    return n


def base_game_roads(d):
    """The bare map's road stubs in the base game's highway, so that map needs no DLC at all."""
    n = 0
    for s in d["segments"]:
        if s["prefab"].startswith("Two Lane Highway"):
            r = game.ok(game.send([f"netinfoset {s['id']} {s['prefab'].replace('Two Lane Highway', 'Highway')}"]))
            if "Connection" in s["prefab"] and not any(x["outside"] and x["building"] for x in r["nodes"]):
                raise RuntimeError(f"{s['id']} at the edge has no outside connection: {r}")
            n += 1
    move = [q["id"] for q in d["nodes"] if any(math.hypot(q["pos"][0] - x, q["pos"][2] - z) < 0.5 for x, z in APART)]
    if len(move) != len(APART):
        raise RuntimeError(f"found {len(move)} of the {len(APART)} SH2 nodes to move")
    game.ok(game.send(["movenode " + " ".join(f"{i} 1.6 -1.92" for i in move)]))
    say(f"  {n} Two Lane Highway pieces are now the base game's Highway")
    return n


def join_runway(d):
    """A straight aeroplane path from each runway end to the nearest node of the passing path."""
    N = {n["id"]: n["pos"] for n in d["nodes"]}
    runway, path = {}, set()
    for s in d["segments"]:
        if s["prefab"] == "Airplane Runway":
            for e in (s["a"], s["b"]):
                runway[e] = runway.get(e, 0) + 1
        elif s["prefab"].startswith("Airplane") and "Path" in s["prefab"]:
            path.update((s["a"], s["b"]))
    ends = [e for e, k in runway.items() if k == 1]
    if not ends:
        return 0
    if any(e in path for e in ends):
        say("  the runway is joined to the aeroplane path already")
        return 0
    for e in ends:
        x, _, z = N[e]
        q = min(path, key=lambda p: math.hypot(N[p][0] - x, N[p][2] - z))
        r = game.ok(game.send([f"harbourpath Airplane Path outside=none height=surface step=540 snap=4",
                               f"{x:.3f} {z:.3f}", f"{N[q][0]:.3f} {N[q][2]:.3f}"], timeout=120))
        say(f"  runway end ({x:.0f}, {z:.0f}) joined to the path at ({N[q][0]:.0f}, {N[q][2]:.0f}): {len(r['newSegments'])} pieces")
    return len(ends)


def joined(d):
    """Whether both runway ends reach the aeroplane path's map-edge piece."""
    link, run, edge = {}, {}, set()
    for s in d["segments"]:
        if s["prefab"].startswith("Airplane") and "Taxi" not in s["prefab"] and "Stop" not in s["prefab"]:
            link.setdefault(s["a"], []).append(s["b"])
            link.setdefault(s["b"], []).append(s["a"])
            if s["prefab"] == "Airplane Runway":
                for e in (s["a"], s["b"]):
                    run[e] = run.get(e, 0) + 1
            if "Connection" in s["prefab"]:
                edge.update((s["a"], s["b"]))
    if not run:
        return None
    seen, todo = set(edge), list(edge)
    while todo:
        for m in link.get(todo.pop(), []):
            if m not in seen:
                seen.add(m)
                todo.append(m)
    return bool(edge) and all(e in seen for e, k in run.items() if k == 1)


def picture(name, view, path):
    from PIL import Image
    x, z, dist, yaw, pitch = view
    # the shot command splits its words on spaces, so the picture goes to a path without any first
    tmp = os.path.join(game.SHOTS, "workshop_preview.png")
    big = game.shot(x, z, dist, yaw, pitch, path=tmp, noon=True, clear=True, full=True)
    os.replace(big, path)
    im = Image.open(path).convert("RGB")
    w = min(im.width, int(im.height * 644 / 360))
    h = int(w * 360 / 644)
    left = (im.width - w) // 2
    small = os.path.splitext(path)[0] + " 644x360.png"
    im.crop((left, 0, left + w, h)).resize((644, 360), Image.LANCZOS).save(small)
    return small


def one(a, m, v):
    src = f"Wellington {a.map} {v}{a.source}"
    out = os.path.join(game.SHOTS, "workshop", f"{a.map} {v}")
    os.makedirs(out, exist_ok=True)
    say(f"== {a.map} {v}: opening \"{src}\"")
    if py("game.py", "editmap", src):
        raise RuntimeError("editmap failed")
    game.ok(game.send(["fps 10"]))
    d = dump(os.path.join(out, "before.json"))
    say(f"  {len(d['segments'])} pieces")
    say("== ship and aeroplane connections")
    n = swap_edges(d)
    n += join_runway(d)
    if v == "bare":
        say("== roads without Mass Transit")
        picture(v, ROADS, os.path.join(out, "roads before.png"))
        base_game_roads(d)
        picture(v, ROADS, os.path.join(out, "roads after.png"))
    else:
        say("== lanes")
        mid = os.path.join(out, "dump.json")
        dump(mid)
        if py("check_lanes.py", "--map", a.map, "--dump", mid, "--fix", out=os.path.join(out, "lanes.txt")):
            raise RuntimeError("check_lanes.py failed, see lanes.txt")
        t = open(os.path.join(out, "lanes.txt"), encoding="utf-8").read().splitlines()
        say("  " + (t[-1] if t else "no output"))
    if v != "bare":
        # a station lays its links to the outside only when it is placed, and these had none, so no
        # train, ship or aeroplane came from outside (27 December 2026)
        r = game.ok(game.send(["stationlinks relay all"], timeout=60))
        say("== links from stations to the outside: " + ", ".join(f"{t['name']} {len(t['links'])}" for t in r["stations"]))
    say("== starting square, sea and checks")
    r = game.ok(game.send(["starttile %d %d" % START[a.map]]))
    say(f"  starting square {r['x']}, {r['z']}")
    import map_in_game
    mean, p10, p90 = map_in_game.sea_state()
    say(f"  sea {mean:+.2f} m from its level on average (p10 {p10:+.2f}, p90 {p90:+.2f})")
    after = os.path.join(out, "dump.json")
    d = dump(after)
    say(f"  {len(d['segments'])} pieces; both runway ends reach the map edge: {joined(d)}")
    if joined(d) is False:
        raise RuntimeError("the runway is not joined to the map edge")
    # the two checks only read the dump, so they run side by side
    jobs = [("check.txt", ["check_net.py", after, "--map", a.map, "--heightmap", m.land, "--out", os.path.join(out, "check.json")]),
            ("routes.txt", ["check_routes.py", after, "--map", a.map])]
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda j: py(*j[1], out=os.path.join(out, j[0])), jobs))

    def line(p):
        return next((l for l in open(p, encoding="utf-8").read().splitlines() if l.startswith("places with problems")
                     or "problems found" in l), "no summary") if os.path.exists(p) else "none"
    for fn in ("check.txt", "routes.txt"):
        say(f"  {fn}: {line(os.path.join(out, fn))}")
        say(f"    12 December: {line(os.path.join(game.SHOTS, f'{a.map} {v}', fn))}")
    q = game.ok(game.send(["mapreqs"], timeout=120))
    json.dump(q, open(os.path.join(out, "mapreqs.json"), "w"), indent=1)
    say("  " + json.dumps({k: q[k] for k in q if k not in ("ok", "buildings")}))
    if not q["publishable"]:
        raise RuntimeError("the game would not allow Publish")
    game.ok(game.send(["fps 30"]))
    snap = picture(v, VIEW[a.map], os.path.join(out, "preview.png"))
    game.ok(game.send(["fps 10"]))
    say(f"  picture {os.path.relpath(snap, ROOT)}")
    if not a.no_save:
        r = game.ok(game.send(["mapsave", f"Wellington {a.map} {v}{a.suffix}",
                               f"Wellington NZ {a.map} {SHOWN[v]}", snap], timeout=400))
        say(f"== saved \"{r['name']}\", {r['bytes'] / 1e6:.1f} MB; other mods' data left out: {r['droppedModData'] or 'none'}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--map", choices=list(START), default="1.5x")
    ap.add_argument("--versions", default=",".join(VERSIONS))
    ap.add_argument("--source", default=" (12 Dec final)")
    ap.add_argument("--suffix", default=" (Workshop)")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()
    bad = []
    vs = [v.strip() for v in a.versions.split(",")]
    for k, v in enumerate(vs, 1):
        t = time.time()
        say(f"[{k}/{len(vs)}] {v}")
        try:
            one(a, maps.get(a.map), v)
        except (Exception, SystemExit) as e:
            bad.append(v)
            say(f"  FAILED {v}: {e}")
        say(f"  {(time.time() - t) / 60:.1f} min")
    say(f"done: {len(vs) - len(bad)} of {len(vs)}" + (f"; failed: {', '.join(bad)}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
