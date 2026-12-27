"""Build every road version of every map side by side, and check each offline.

    python scripts/build_matrix.py                       every map, versions primary to residential
    python scripts/build_matrix.py --maps 1.5x,1.75x --versions residential --jobs 4
    python scripts/build_matrix.py --out-dir C:/somewhere/else   (a trial: the repo's files untouched)

Each job is make_networks.py for one map and one version (the road classes of build_versions.py,
with the stubs at the main roads' loose ends), written to "<map folder>/<map stem> <version>
roads.xml" and "... railways.xml" as build_versions.py writes them, or into --out-dir. Up to --jobs
run at once, the biggest first (residential, then tertiary and so on, the larger maps first), so
the last to finish are the quick ones. Each job's output goes to cache/logs/matrix/<map>
<version>.log. Once a job's files are written, check_net counts their problems against the map's
own "with roads" heightmap, beside the same counts for the files in the last commit where there
are any.

At the end a table gives each job's time, its road and rail pieces against the game's limits
(36,864 segments, 32,768 nodes), and its check, and cache/logs/matrix/summary.json keeps the same.

A build runs on one core, and the default is half the logical cores, which is the real cores on a
machine with two threads a core: more than that and each build runs at about half speed (10 at
once on this machine's 6 cores, 7 December 2026), which slows the biggest, whose time is the
run's. Only the first job, the biggest, gets worker processes (CORNER_WORKERS, CHECK_WORKERS).
Each takes one to two GB of memory at most (measured 7 December 2026 on the residential builds).
"""
import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import maps
from build_versions import VERSIONS, EXTRA

LOGS = os.path.join(ROOT, "cache", "logs", "matrix")
SEG_LIMIT, NODE_LIMIT = 36864, 32768
SIZE = {"true scale": 4, "1.2x": 3, "1.5x": 2, "1.75x": 1}      # roughly how much street each map holds
t0 = time.time()
_lock = threading.Lock()


def say(line):
    with _lock:
        print(f"[{time.time() - t0:5.0f}s] {line}", flush=True)


def script(name, *args):
    return [sys.executable, "-I", os.path.join(HERE, name)] + list(args)


def stem(m, version, out_dir):
    if out_dir:
        return os.path.join(out_dir, f"{m.stem} {version}")
    return os.path.join(ROOT, m.folder, f"{m.stem} {version}")


def pieces(log):
    """(road segments, road nodes, rail segments, rail nodes) from a build's log."""
    found = {}
    with open(log, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            mt = re.match(r"(roads|railways): (\d+) nodes, (\d+) segments", line)
            if mt:
                found[mt.group(1)] = (int(mt.group(3)), int(mt.group(2)))   # the last of each is the build proper
    r, w = found.get("roads", (0, 0)), found.get("railways", (0, 0))
    return r[0], r[1], w[0], w[1]


def check_files(roads, rails, land, env=None):
    out = subprocess.run(script("build_matrix.py", "--check", roads, rails, land), cwd=ROOT,
                         capture_output=True, text=True, env=env)
    if out.returncode:
        raise RuntimeError(out.stderr.strip().splitlines()[-1] if out.stderr.strip() else "the check failed")
    return json.loads(out.stdout.strip().splitlines()[-1])


def committed(rel_roads, rel_rails, land, tag, env=None):
    """The check's counts for the files in the last commit, or None where git has none."""
    import tempfile
    import buildcache
    try:
        ids = [subprocess.run(["git", "rev-parse", f"HEAD:{p}"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip() for p in (rel_roads, rel_rails)]
    except (OSError, subprocess.CalledProcessError):
        return None

    def compute():
        with tempfile.TemporaryDirectory() as tmp:
            files = []
            for oid, name in zip(ids, ("roads.xml", "railways.xml")):
                f = os.path.join(tmp, name)
                with open(f, "wb") as fh:
                    fh.write(subprocess.run(["git", "cat-file", "blob", oid], cwd=ROOT, capture_output=True,
                                            check=True).stdout)
                files.append(f)
            return check_files(files[0], files[1], land, env)
    # kept by the files' git object ids and the heightmap, so each commit's files are checked once
    return buildcache.cached("check", ids + [buildcache.file_hash(land)],
                             [("check_net", "check"), ("check_net", "load_xml")], compute, tag=tag)


def job(m, version, classes, a, n, total, results):
    key = f"{m.name} {version}"
    # The first job is the biggest, and its time is the run's: it alone gets worker processes
    # for its junction cuts and its check. The others run on one core each, so they don't slow
    # it by crowding the machine's cores.
    env = dict(os.environ)
    if n > 1:
        env.update(CORNER_WORKERS="0", CHECK_WORKERS="0")
    log = os.path.join(LOGS, f"{key}.log")
    out = stem(m, version, a.out_dir)
    cmd = script("make_networks.py", "--heightmap", os.path.relpath(m.land, ROOT), *m.args(),
                 "--out", out, "--classes", classes, "--end-stubs", *EXTRA.get(version, []))
    say(f"start {n}/{total}: {key}")
    start = time.time()
    rec = {"map": m.name, "version": version}
    try:
        with open(log, "w", encoding="utf-8") as fh:
            fh.write(" ".join(cmd) + "\n")
            fh.flush()
            code = subprocess.run(cmd, cwd=ROOT, stdout=fh, stderr=subprocess.STDOUT, env=env).returncode
        rec["seconds"] = round(time.time() - start)
        if code:
            raise RuntimeError(f"make_networks.py failed with exit code {code}; see {log}")
        rs, rn, ws, wn = pieces(log)
        rec.update(road_segments=rs, road_nodes=rn, rail_segments=ws, rail_nodes=wn)
        fits = rs + ws <= SEG_LIMIT and rn + wn <= NODE_LIMIT
        say(f"built {key} in {rec['seconds']}s: {rs + ws:,} segments, {rn + wn:,} nodes"
            + ("" if fits else "  OVER THE GAME'S LIMITS"))
        if a.check:
            rec["check"] = check_files(out + " roads.xml", out + " railways.xml", m.land, env)
            rel = f"{m.folder}/{m.stem} {version}"
            rec["committed"] = committed(rel + " roads.xml", rel + " railways.xml", m.land,
                                         f"matrix_{m.name.replace(' ', '_')}_{version}", env)
            now, before = rec["check"], rec["committed"]
            line = f"checked {key}: {sum(now.values())} problems"
            if before is not None:
                line += f" ({sum(before.values())} in the last commit)"
            say(line + ": " + ", ".join(f"{k} {v}" + (f" ({before.get(k, 0)})" if before is not None else "")
                                        for k, v in now.items()))
    except Exception as e:
        rec["error"] = str(e)
        say(f"STOPPED {key}: {e}")
    rec["total_seconds"] = round(time.time() - start)
    results.append(rec)


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--maps", default=",".join(maps.NAMES))
    ap.add_argument("--versions", default="bare,primary,secondary,tertiary,residential")
    ap.add_argument("--jobs", type=int, default=max(1, (os.cpu_count() or 2) // 2))
    ap.add_argument("--out-dir", help="write the files here instead of the maps' folders")
    ap.add_argument("--no-check", dest="check", action="store_false")
    ap.add_argument("--check", nargs=3, metavar=("ROADS", "RAILS", "LAND"), dest="check_one", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.check_one:
        import build_all
        print(json.dumps(build_all.counts(*a.check_one)))
        return
    by_name = dict(VERSIONS)
    versions = [v.strip() for v in a.versions.split(",") if v.strip()]
    unknown = [v for v in versions if v not in by_name]
    if unknown:
        sys.exit(f"no such version: {', '.join(unknown)}; choose from {', '.join(by_name)}")
    names = [n.strip() for n in a.maps.split(",") if n.strip()]
    ms = [maps.get(n) for n in names]
    global LOGS
    if a.out_dir:
        a.out_dir = os.path.abspath(a.out_dir)
        os.makedirs(a.out_dir, exist_ok=True)
        LOGS = os.path.join(a.out_dir, "logs")      # a trial's logs beside its files, not over the repo's
    os.makedirs(LOGS, exist_ok=True)
    import build_all
    say("OpenStreetMap data and tiles for " + ", ".join(names))
    build_all.prefetch(names)
    order = [v for v, _ in VERSIONS]
    todo = sorted(((m, v) for m in ms for v in versions),
                  key=lambda mv: (-order.index(mv[1]), -SIZE.get(mv[0].name, 0)))
    say(f"{len(todo)} build(s), {a.jobs} at a time; logs in {os.path.relpath(LOGS, ROOT)}")
    results, queue = [], list(enumerate(todo, 1))
    qlock = threading.Lock()

    def worker():
        while True:
            with qlock:
                if not queue:
                    return
                n, (m, v) = queue.pop(0)
            job(m, v, by_name[v], a, n, len(todo), results)

    threads = [threading.Thread(target=worker) for _ in range(min(a.jobs, len(todo)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    results.sort(key=lambda r: (names.index(r["map"]), versions.index(r["version"])))
    with open(os.path.join(LOGS, "summary.json"), "w", encoding="utf-8") as fh:
        json.dump(results, fh, indent=1)
    print(f"\n{'map':<11}{'version':<13}{'build':>7}{'segments':>10}{'nodes':>8}  check (last commit)")
    for r in results:
        segs = r.get("road_segments", 0) + r.get("rail_segments", 0)
        nodes = r.get("road_nodes", 0) + r.get("rail_nodes", 0)
        chk = r.get("check")
        before = r.get("committed")
        text = r.get("error") or (f"{sum(chk.values())}" + (f" ({sum(before.values())})" if before is not None else "")
                                  if chk is not None else "")
        print(f"{r['map']:<11}{r['version']:<13}{r.get('seconds', 0):>6}s{segs:>10,}{nodes:>8,}  {text}")
    say(f"all done; {sum(1 for r in results if 'error' in r)} failed")


if __name__ == "__main__":
    main(sys.argv[1:])
