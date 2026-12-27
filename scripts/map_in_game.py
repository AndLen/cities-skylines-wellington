"""Put one map and one network version into the running game, dress it and save it as its own map.

    python scripts/map_in_game.py 1.5x                 the default network (motorways, main roads)
    python scripts/map_in_game.py 1.5x residential     the residential version's files
    python scripts/map_in_game.py 1.5x residential --no-save --no-survey

Each step prints a line first. In order:
  1. if the game holds another map, other_map.py NAME (saves nothing over a true-scale save it
     didn't make, pushes this map's land, builds its default network, checks it, takes shots)
  2. a version: clears the network and builds the version's roads and railways
  2b. the real street names from OpenStreetMap (names.py --map)
  3. the trees and paint for this map (cleartrees all, plant; paintclear all, paint)
  4. outside connections (game.py outside connect)
  5. the sea: waterfill clear; the true-scale map's harbour sources (and two at the inner ends of
     Lambton Harbour and Evans Bay) moved onto this map where the water is deep, since the game's
     evaporation outruns the sea coming in at the map edge; then the frame rate unlimited until the water's mean surface over
     the whole map settles within SEA_OK of the sea level, or SEA_WAIT seconds pass
  6. a dump, check_net and check_routes, into shots/<map> <version>/
  7. close, low-angle survey shots for a visual review: every flagged place (up to SURVEY_MAX,
     worst first) and a sample of tight bends and steep pieces the checks did not flag, with an
     index.json of what each shot is
  8. saves the map as "Wellington <map> <version>", or "Wellington <map> main roads" for the default
     network (a new name; refuses to overwrite)

The game must be in the Map Editor with the bridge mod. The frame rate is held at 5 while the
scripts work, and raised for the water.
"""
import argparse
import json
import math
import os
import subprocess
import sys
import time

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cycle
import game
import maps

ROOT = game.ROOT
PY = sys.executable
SEA_OK = 0.15        # metres: the mean water surface over the sea within this of the sea level
SEA_WAIT = 1800      # seconds at most for the sea to settle
SURVEY_MAX = 60      # flagged places shot at most
SAMPLE_BENDS = 25    # unflagged tight bends and steep pieces shot as well


def step(msg):
    print(f"== {msg}", flush=True)


def run(*args, out=None):
    cmd = [PY, "-I", os.path.join(ROOT, "scripts", args[0])] + list(args[1:])
    if out:
        with open(out, "w", encoding="utf-8") as fh:
            return subprocess.run(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT).returncode
    return subprocess.run(cmd, cwd=ROOT).returncode


def files_for(m, version):
    if not version:
        return m.files
    return [f"{m.base} {version} roads.xml", f"{m.base} {version} railways.xml"]


# the inner ends of Lambton Harbour and Evans Bay in true-scale coordinates: on the larger maps the
# harbour is too long for the sea at the map edge to make up the game's evaporation there
INNER_HARBOUR = [{"name": "harbour, Lambton (inner end)", "x": -3053, "z": -2080, "target": 40, "rate": 65535},
                 {"name": "harbour, Evans Bay (inner end)", "x": -1303, "z": -4362, "target": 40, "rate": 65535}]
DEEP = 3.0           # metres: a harbour source goes only where the sea is at least this deep


def harbour_sources(m):
    """The true-scale map's harbour sources and the two inner ones moved onto this map's frame,
    where the ground is at least DEEP under the sea level. Places them unless the game has
    sources already. Returns what it placed."""
    import water
    have = water.sources()
    if have["sources"]:
        print(f"  the game has {len(have['sources'])} water sources already; adding none", flush=True)
        return []
    sea = have["seaLevel"]
    src = json.load(open(os.path.join(ROOT, maps.get(maps.TRUE).folder, "Wellington water sources.json"),
                         encoding="utf-8"))["sources"]
    f = m.frame()
    placed = []
    for s in [s for s in src if s["name"].startswith("harbour")] + INNER_HARBOUR:
        x, z = (float(v) for v in f.from_true(s["x"], s["z"]))
        if abs(x) > 8500 or abs(z) > 8500:
            continue
        a = water.box_all(x - 8, z - 8, x + 8, z + 8)
        ground = float(np.asarray(a.get("block", a["ground"])).min())
        if ground > sea - DEEP:
            print(f"  {s['name']}: ground {ground:.1f} m, too shallow here; skipped", flush=True)
            continue
        water.add(round(x), round(z), s["target"], s["rate"])
        placed.append({"name": s["name"], "x": round(x), "z": round(z), "target": s["target"], "rate": s["rate"]})
        print(f"  {s['name']} at {x:.0f}, {z:.0f}", flush=True)
    return placed


def sea_state():
    import water
    a = water.box_all(-8640, -8640, 8640, 8640)
    d = a["depth"]
    g = a.get("block", a["ground"])
    wet = d > 0.05
    off = (g + d)[wet] - game.ok(game.send(["watersample 0 0"]))["seaLevel"]
    return float(off.mean()), float(np.percentile(off, 10)), float(np.percentile(off, 90))


def survey_pick(probs, n):
    """Up to n flagged places, taken from every check type in turn (each type's list in the
    check's own order, worst first), so a long list of one type can't crowd out the rest, and
    skipping a place within 30 m of one already taken."""
    by_type = {}
    for p in probs:
        by_type.setdefault(p["type"], []).append(p)
    out = []
    while len(out) < n and any(by_type.values()):
        for t in list(by_type):
            while by_type[t]:
                p = by_type[t].pop(0)
                if all(math.hypot(p["x"] - q["x"], p["z"] - q["z"]) > 30 for q in out):
                    out.append(p)
                    break
            if len(out) >= n:
                break
    return out


def sample_places(dump, flagged, n):
    """Tight bends and steep pieces of the dump the checks did not flag, spread over the map."""
    segs = json.load(open(dump, encoding="utf-8"))["segments"]
    near = np.array([(p["x"], p["z"]) for p in flagged]) if flagged else np.zeros((0, 2))
    cands = []
    for s in segs:
        b = np.array(s["bez"], float)
        if "Train" in (s["prefab"] or ""):
            continue
        a0, a1 = b[1] - b[0], b[3] - b[2]
        n0, n1 = np.hypot(a0[0], a0[2]), np.hypot(a1[0], a1[2])
        length = sum(np.hypot(*(b[i + 1] - b[i])[[0, 2]]) for i in range(3))
        if n0 < 1e-6 or n1 < 1e-6 or length < 4:
            continue
        turn = math.degrees(math.acos(max(-1, min(1, (a0[0] * a1[0] + a0[2] * a1[2]) / (n0 * n1)))))
        grade = abs(b[3][1] - b[0][1]) / length
        score = turn / 90 + grade / 0.15
        mid = (b[0] + b[3]) / 2
        if len(near) and np.hypot(*(near - mid[[0, 2]]).T).min() < 60:
            continue
        cands.append((score, float(mid[0]), float(mid[2]), round(turn), round(grade * 100, 1), s["prefab"]))
    cands.sort(reverse=True)
    out, taken = [], []
    for c in cands:
        if all(math.hypot(c[1] - x, c[2] - z) > 400 for x, z in taken):
            out.append(c); taken.append((c[1], c[2]))
        if len(out) >= n:
            break
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("map", choices=maps.NAMES)
    ap.add_argument("version", nargs="?", default="")
    ap.add_argument("--no-save", action="store_true")
    ap.add_argument("--name", help="save under this map name instead of \"Wellington <map> <version>\"")
    ap.add_argument("--no-survey", action="store_true")
    ap.add_argument("--no-sea", action="store_true")
    ap.add_argument("--resume", action="store_true", help="start at step 6 (dump, checks, survey, save)")
    a = ap.parse_args()
    m = maps.get(a.map)
    files = files_for(m, a.version)
    for f in files:
        if not os.path.exists(f):
            raise SystemExit(f"no such file: {f}")
    label = f"{a.map} {a.version}".strip()
    out = os.path.join(game.SHOTS, label)
    os.makedirs(out, exist_ok=True)
    t0 = time.time()
    game.ok(game.send(["fps 5"]))

    if a.resume and game.map_in_game() != a.map:
        raise SystemExit(f"--resume: the game holds {game.map_in_game()}, not {a.map}")
    fresh = game.map_in_game() != a.map and not a.resume
    if fresh:
        # what make_harbour.py placed for the last map (buildings and paths) is not part of any
        # network file, so clearing the network leaves it; take it away first
        last = game.map_in_game()
        placed = os.path.join(ROOT, "cache", "harbour_placed.json" if last == maps.TRUE
                              else f"harbour_placed.{last}.json")
        if last and os.path.exists(placed):
            made = json.load(open(placed, encoding="utf-8"))
            args = [k + "=" + ",".join(str(i) for i in made[key])
                    for k, key in (("b", "buildings"), ("s", "segments"), ("n", "nodes")) if made[key]]
            if args:
                ans = game.ok(game.send(["harbourremove " + " ".join(args)], timeout=300))
                print(f"  took away the {last} map's harbour: {ans['buildings']} buildings, {ans['segments']} path pieces", flush=True)
            os.replace(placed, placed + ".removed")
        game.ok(game.send(["clear Ship Path|Ferry Path|Airplane Path"], timeout=300))
        step(f"1/8 the game holds {game.map_in_game()}: other_map.py {a.map} (land, default network, check, shots)")
        if run("other_map.py", a.map):
            raise SystemExit("other_map.py failed")
        # water sources stay in the game when its land changes; the last map's are in the wrong places
        import water
        old = water.sources()["sources"]
        if old:
            water.remove([s["id"] for s in old])
            print(f"  removed the last map's {len(old)} water sources", flush=True)
    else:
        step(f"1/8 the game already holds the {a.map} map")
    # other_map.py has just built the default network; otherwise the game may hold any version
    if a.resume:
        step("resuming at step 6: the network, trees, paint, connections and sea are as the game has them")
    elif a.version or not fresh:
        step(f"2/8 clearing the network and building {', '.join(os.path.basename(f) for f in files)}")
        # A station saved with the map keeps its own track when the railway under it is cleared
        # and laid again, so it ends up beside the new line with buffer stops at both ends
        # (7 December 2026). Take the plan's stations out first and place them again after.
        splan = m.base + " stations.json"
        had_stations = 0
        if os.path.exists(splan):
            prefabs = {e["prefab"] for e in json.load(open(splan, encoding="utf-8"))["stations"]}
            for b in game.ok(game.send(["buildingsnear 0 0 13000"], timeout=300))["buildings"]:
                if b["name"] in prefabs:
                    game.ok(game.send([f"stationremove {b['id']}"], timeout=60))
                    had_stations += 1
            if had_stations:
                print(f"  took out {had_stations} stations saved with the map; they are placed again after the build", flush=True)
        others = [f for v in ("", "tertiary", "residential") for f in files_for(m, v) if os.path.exists(f)]
        ans = game.ok(game.send(["clear " + "|".join(cycle.pieces(others))], timeout=300))
        print(f"  removed {ans['segments']} segments", flush=True)
        for f in files:
            ans = game.ok(game.send(game.build_lines(f), timeout=3600))
            print(f"  {os.path.basename(f)}: {ans['nodes']} nodes, {ans['segments']} segments, {ans['errorCount']} errors", flush=True)
            for e in ans["errors"][:10]:
                print("    " + e)
        game.forget_built(f"the {label} network")
        if a.version == "bare":
            strip_buildings()
            had_stations = 0             # bare has no stations: not placed again
        if had_stations:
            step("2a/8 the stations again, on the new railway (make_stations.py, then --place)")
            if run("make_stations.py", "--map", a.map) or run("make_stations.py", "--map", a.map, "--place"):
                raise SystemExit("make_stations.py failed")
        if a.version != "bare":
            # the clear took away whatever joined each harbour's own road to the streets
            step("2a/8 a road from each harbour to the nearest street (harbour_links.py)")
            if run("harbour_links.py", "--map", a.map):
                print("  harbour_links.py could not lay every link; see above", flush=True)
            # and the cargo hub's own siding to the railway, so cargo trains can reach it
            step("2a/8 a track from each cargo hub's siding to the railway (cargo_rail.py)")
            if run("cargo_rail.py", "--map", a.map):
                print("  cargo_rail.py could not lay every link; see above", flush=True)

    if not a.resume:
        steps_2b_to_5(a, m, out)
    six_to_eight(a, m, out, t0)


# what the bare version keeps of the game's buildings: the outside connections and the pillars
# under its own decks
BARE_KEEPS = ("Connection", "Pillar")


def strip_buildings():
    """The bare version is the land, the motorways' stubs at the edge and the railway, and nothing
    else (10 December 2026: the 1.5x and 1.75x bare maps had kept the harbour, the airport and the
    stations of the saved map they were put on). Takes away every harbour, ferry and airport
    building with its own paths (harbourlist, harbourremove), every ship, ferry and aeroplane
    path, and any station, and says what else is left."""
    step("2a/8 bare: taking away the harbour, airport and stations saved with the map")
    h = game.ok(game.send(["harbourlist"], timeout=300))
    ids = [b["id"] for b in h.get("buildings", [])]
    if ids:
        ans = game.ok(game.send(["harbourremove b=" + ",".join(str(i) for i in ids)], timeout=300))
        print(f"  took away {ans.get('buildings', len(ids))} harbour, ferry and airport building(s), "
              f"{ans.get('segments', 0)} path piece(s)", flush=True)
    game.ok(game.send(["clear Ship Path|Ferry Path|Airplane Path"], timeout=300))
    left = [b for b in game.ok(game.send(["buildingsnear 0 0 13000"], timeout=300))["buildings"]
            if not any(w in (b["name"] or "") for w in BARE_KEEPS)]
    stations = [b for b in left if "Station" in (b["name"] or "") or "Stop" in (b["name"] or "")]
    for b in stations:
        game.ok(game.send([f"stationremove {b['id']}"], timeout=60))
    if stations:
        print(f"  took away {len(stations)} station(s)", flush=True)
    others = [b for b in left if b not in stations]
    if others:
        print(f"  still in the map, not taken away: " + ", ".join(sorted({b['name'] for b in others})), flush=True)


def steps_2b_to_5(a, m, out):
    step("2b/8 real street names (names.py)")
    run("names.py", "--map", a.map)

    step("3/8 trees and paint")
    game.ok(game.send(["cleartrees all"], timeout=300))
    run("game.py", "plant")
    run("game.py", "paintclear", "all")
    run("game.py", "paint")

    step("4/8 outside connections")
    run("game.py", "outside", "connect")

    if not a.no_sea:
        step(f"5/8 the sea: refill to the sea level, then let it settle (up to {SEA_WAIT // 60} min)")
        game.ok(game.send(["waterfill clear"], timeout=120))
        placed = harbour_sources(m)
        game.ok(game.send(["fps 0"]))
        t = time.time()
        while True:
            time.sleep(30)
            mean, p10, p90 = sea_state()
            print(f"  {time.time() - t:5.0f}s: sea mean {mean:+.2f} m, p10 {p10:+.2f}, p90 {p90:+.2f}", flush=True)
            if (abs(mean) <= SEA_OK and time.time() - t > 120) or time.time() - t > SEA_WAIT:
                break
        json.dump({"mean": mean, "p10": p10, "p90": p90, "seconds": round(time.time() - t), "sources": placed},
                  open(os.path.join(out, "sea.json"), "w"))
        game.ok(game.send(["fps 5"]))



def six_to_eight(a, m, out, t0):
    label = f"{a.map} {a.version}".strip()
    step("6/8 dump, check_net and check_routes")
    dump = os.path.join(out, "dump.json")
    run("game.py", "dump", dump)
    checked = os.path.join(out, "check.json")
    run("check_net.py", dump, "--map", a.map, "--heightmap", m.land, "--out", checked, out=os.path.join(out, "check.txt"))
    run("check_routes.py", dump, "--map", a.map, out=os.path.join(out, "routes.txt"))
    for fn in ("check.txt", "routes.txt"):
        lines = open(os.path.join(out, fn), encoding="utf-8").read().splitlines()
        print("  " + next((l for l in lines if l.startswith("places with problems") or "problems found" in l
                           or l.startswith("road graph")), lines[0] if lines else ""), flush=True)

    if not a.no_survey:
        probs = json.load(open(checked, encoding="utf-8")) if os.path.exists(checked) else []
        bends = sample_places(dump, probs, SAMPLE_BENDS)
        picked = survey_pick(probs, SURVEY_MAX)
        todo = [(p["type"], p["x"], p["z"], {k: v for k, v in p.items() if k not in ("x", "z", "type")})
                for p in picked] + [("sample", x, z, {"turn": t, "grade%": g, "piece": pf})
                                    for _, x, z, t, g, pf in bends]
        step(f"7/8 survey shots: {min(len(probs), SURVEY_MAX)} flagged places (of {len(probs)}) and {len(bends)} unflagged bends and steep pieces")
        sdir = os.path.join(out, "survey")
        os.makedirs(sdir, exist_ok=True)
        index = []
        for k, (t, x, z, det) in enumerate(todo, 1):
            print(f"  [{k}/{len(todo)}] {t} at {x:.0f}, {z:.0f}", flush=True)
            # flagged places close and low; samples higher, since a low camera often sits in trees
            q = game.shot(x, z, 70, 35, 40) if t != "sample" else game.shot(x, z, 110, 35, 50)
            name = f"{k:03d}_{t}" + os.path.splitext(q)[1]
            os.replace(q, os.path.join(sdir, name))
            index.append({"file": name, "type": t, "x": x, "z": z, "detail": det})
        json.dump(index, open(os.path.join(sdir, "index.json"), "w"), indent=1, default=str)

    if not a.no_save:
        name = a.name or f"Wellington {a.map} {a.version or 'main roads'}"
        step(f"8/8 saving the map as \"{name}\"")
        run("game.py", "save", name)
    step(f"done in {(time.time() - t0) / 60:.0f} min; results in {os.path.relpath(out, ROOT)}")


if __name__ == "__main__":
    main()
