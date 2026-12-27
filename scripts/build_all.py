"""Build the three versions of the Wellington map (true scale, 1.5x and the 1.75x core) and the
Move It files. Works on Windows, Mac and Linux. The maps come from maps.py.

Each map has its own chain of steps: the heightmap (make_map.py), the seawall strip and shore
(seawall.py --apply) and the motorways, main roads and railways (make_networks.py), and on the
true-scale map the paths of SH1 and SH2's concrete median wall for the mod (medians.py). The chains
share no files, so they run side by side, one process each, and each writes a log to
cache/logs/build <map>.log. The trees for the true-scale map (make_trees.py) start once its
network is built. Each chain ends with the offline check (check_net.check against that map's own
"with roads" heightmap), printed beside the counts for the files in the last commit.

Before the chains start, the OpenStreetMap data every map needs is fetched in turn (only when
the cache in cache/osm doesn't cover it), and so are its Terrarium and LiDAR tiles (only those
missing from cache/terrain and cache/lidar), so the chains never download into the same file.

Options:
  --maps "1.5x,1.75x"   build only these maps (default: all three)
  --serial              run the chains one after another
  --no-trees            leave out make_trees.py
  --no-check            leave out the offline check at the end of each chain
  --wrap "CMD ARGS"     put this command in front of each make_map.py and make_networks.py, such
                        as a script that waits for a free slot when other builds run at the same
                        time (split on spaces, so no spaces in its paths)

Downloads are cached in cache/, and the slow stages of the network build in cache/build and
cache/lidar, so a rebuild after the first takes about a minute.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import maps

LOGS = os.path.join(ROOT, "cache", "logs")
t0 = time.time()
_print_lock = threading.Lock()


def say(line):
    with _print_lock:
        print(f"[{time.time() - t0:4.0f}s] {line}", flush=True)


def script(name, *args):
    return [sys.executable, "-I", os.path.join(HERE, name)] + list(args)


def chain(m):
    """The steps of one map's chain, as (what, command, heavy)."""
    heightmap = script("make_map.py", "--name", m.stem, *m.args(), "--out", m.folder, "--source", "lidar")
    seawall = script("seawall.py", "--apply") + ([] if m.is_true_scale else ["--map", m.name])
    network = script("make_networks.py", "--heightmap", m.rel + " with roads.png", *m.args(), "--out", m.rel)
    steps = [("heightmap (make_map.py)", heightmap, True),
             ("seawall strip and shore (seawall.py --apply)", seawall, False),
             ("motorways, main roads and railways (make_networks.py)", network, True)]
    if m.is_true_scale:
        # the concrete median wall's paths for the mod (game.py medians set), from the roads file
        steps.append(("concrete median paths (medians.py)", script("medians.py"), False))
    return steps


def prefetch(names):
    """Fetch the OpenStreetMap data each map's make_map.py and make_networks.py read, one map
    after another, where cache/osm doesn't cover it yet (reading only the small _bbox files when
    it is covered), and the Terrarium and LiDAR tiles each map's heightmap reads."""
    import make_map as mm
    kinds = [("roads", mm.roads), ("roads_construction", mm.roads_construction),
             ("rail_closed", mm.rail_closed),
             ("coastline", mm.coastline), ("rivers", mm.rivers)]
    for name in names:
        m = maps.get(name)
        bbox = mm.frame(m.lat, m.lon, m.scale)
        for kind, fetch in kinds:
            box_p = os.path.join(mm.OSM, f"{kind}_bbox.json")
            if os.path.exists(box_p) and os.path.exists(os.path.join(mm.OSM, f"{kind}.json")):
                if mm.covers(json.load(open(box_p, encoding="utf-8")), bbox):
                    continue
            say(f"OpenStreetMap {kind} for the {name} map is not all in the cache; fetching what is missing")
            fetch(bbox)
        # the Terrarium and LiDAR tiles make_map.py reads, downloaded only where missing and
        # nothing decoded, so the chains never download the same tile at once
        mm.terrain_tiles(m.lat, m.lon, m.scale)
        la, lo = mm.grid_latlon(m.lat, m.lon, m.scale)
        mm.lidar.fetch(la, lo, 2 * mm.GAME_HALF / (mm.N - 1) / m.scale, label=f"{name}: ")


# ---------------------------------------------------------------- the offline check
def counts(roads, rails, land):
    """check_net's problems in the two Move It files on this ground, counted by type."""
    import contextlib, io
    from collections import Counter
    import check_net as cn
    with contextlib.redirect_stdout(io.StringIO()):
        probs = cn.check(cn.load_xml([roads, rails]), land)
    return dict(sorted(Counter(p["type"] for p in probs).items()))


def committed_counts(m):
    """The same counts for the map's files and heightmap in the last commit, kept in the build
    cache by the files' git object ids, or None when git can't give them."""
    import tempfile
    import buildcache
    paths = [m.rel + " roads.xml", m.rel + " railways.xml", m.rel + " with roads.png"]
    try:
        ids = [subprocess.run(["git", "rev-parse", f"HEAD:{p}"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip() for p in paths]
    except (OSError, subprocess.CalledProcessError):
        return None

    def compute():
        with tempfile.TemporaryDirectory() as tmp:
            files = []
            for oid, p in zip(ids, paths):
                f = os.path.join(tmp, os.path.basename(p))
                with open(f, "wb") as fh:
                    fh.write(subprocess.run(["git", "cat-file", "blob", oid], cwd=ROOT, capture_output=True,
                                            check=True).stdout)
                files.append(f)
            return counts(*files)
    return buildcache.cached("check", ids, [("check_net", "check"), ("check_net", "load_xml")], compute,
                             tag=buildcache.frame_tag(m.lat, m.lon, m.scale))


def check_main(name):
    """build_all.py --check-map NAME: print the check's counts for the built files and for the
    committed ones, as one line of JSON last."""
    m = maps.get(name)
    now = counts(m.roads, m.railways, m.land)
    before = committed_counts(m)
    print(json.dumps({"now": now, "committed": before}))


def summary(name, result):
    now, before = result.get("now") or {}, result.get("committed")
    total = sum(now.values())
    line = f"{name}: {total} problems now"
    if before is not None:
        line += f", {sum(before.values())} in the last commit"
    kinds = sorted(set(now) | set(before or {}))
    parts = []
    for k in kinds:
        a = now.get(k, 0)
        parts.append(f"{k} {a}" if before is None else f"{k} {a} ({before.get(k, 0)})")
    return line + ("\n      " + ", ".join(parts) if parts else "")


# ---------------------------------------------------------------- running the chains
def run(name, n, total, what, cmd, log, heavy, wrap):
    full = (wrap + cmd) if (heavy and wrap) else cmd
    say(f"{name}: step {n}/{total}: {what}")
    start = time.time()
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(f"\n=== step {n}/{total}: {what} ===\n{' '.join(full)}\n")
        fh.flush()
        code = subprocess.run(full, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT).returncode
    if code:
        raise RuntimeError(f"{name}: step {n}/{total} ({what}) failed with exit code {code}; see {log}")
    say(f"{name}: step {n}/{total} done in {time.time() - start:.0f}s")


def map_chain(name, a, results, errors):
    m = maps.get(name)
    log = os.path.join(LOGS, f"build {name}.log")
    open(log, "w").close()
    steps = chain(m)
    trees = m.is_true_scale and a.trees
    total = len(steps) + int(a.check) + int(trees)
    tree_proc = tree_fh = None
    try:
        for n, (what, cmd, heavy) in enumerate(steps, 1):
            run(name, n, total, what, cmd, log, heavy, a.wrap)
        n = len(steps)
        if trees:
            n += 1
            say(f"{name}: step {n}/{total}: trees (make_trees.py), beside the check")
            tree_log = os.path.join(LOGS, "build trees.log")
            tree_fh = open(tree_log, "w", encoding="utf-8")
            tree_start = time.time()
            tree_proc = subprocess.Popen(script("make_trees.py"), cwd=ROOT, stdout=tree_fh, stderr=subprocess.STDOUT)
        if a.check:
            n += 1
            say(f"{name}: step {n}/{total}: offline check (check_net) against its own heightmap")
            start = time.time()
            out = subprocess.run(script("build_all.py", "--check-map", name), cwd=ROOT, capture_output=True, text=True)
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(out.stdout + out.stderr)
            if out.returncode:
                raise RuntimeError(f"{name}: the check failed; see {log}")
            results[name] = json.loads(out.stdout.strip().splitlines()[-1])
            say(f"{name}: check done in {time.time() - start:.0f}s: " + summary(name, results[name]))
        if tree_proc:
            code = tree_proc.wait()
            if code:
                raise RuntimeError(f"{name}: make_trees.py failed with exit code {code}; see {tree_log}")
            say(f"{name}: trees done in {time.time() - tree_start:.0f}s")
        say(f"{name}: all done")
    except Exception as e:
        errors[name] = str(e)
        say(f"{name}: STOPPED: {e}")
    finally:
        # a chain that stops leaves no make_trees.py running after build_all.py exits
        if tree_proc is not None:
            if tree_proc.poll() is None:
                say(f"{name}: stopping make_trees.py, since the chain stopped")
                tree_proc.kill()
            tree_proc.wait()
        if tree_fh is not None:
            tree_fh.close()


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--maps", default=",".join(maps.NAMES))
    ap.add_argument("--serial", action="store_true")
    ap.add_argument("--no-trees", dest="trees", action="store_false")
    ap.add_argument("--no-check", dest="check", action="store_false")
    ap.add_argument("--wrap", default="", help="a command put in front of the heavy steps")
    ap.add_argument("--check-map", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.check_map:
        return check_main(a.check_map)
    a.wrap = a.wrap.split()
    names = [n.strip() for n in a.maps.split(",") if n.strip()]
    for n in names:
        maps.get(n)
    os.makedirs(LOGS, exist_ok=True)
    say("OpenStreetMap data for " + ", ".join(names))
    prefetch(names)
    say(f"building {len(names)} map(s) {'one after another' if a.serial else 'side by side'}; "
        f"logs in {os.path.relpath(LOGS, ROOT)}")
    results, errors = {}, {}
    threads = [threading.Thread(target=map_chain, args=(n, a, results, errors)) for n in names]
    for t in threads:
        t.start()
        if a.serial:
            t.join()
    for t in threads:
        t.join()
    print(flush=True)
    for n in names:
        if n in results:
            print("  " + summary(n, results[n]))
    for n, e in errors.items():
        print(f"  {n}: {e}")
    print(f"all done in {time.time() - t0:.0f}s" + (" with errors" if errors else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
