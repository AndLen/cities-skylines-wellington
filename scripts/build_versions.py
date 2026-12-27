"""Build the versions of the true-scale map's road network, one for each set of road classes, each
into its own named files beside the default ones (TODO.md, "Several versions of each map").

    python scripts/build_versions.py                 every version
    python scripts/build_versions.py tertiary        just the ones named
    python scripts/build_versions.py --map 1.2x residential
                                                     on another map (scripts/maps.py)

Each version is make_networks.py with --classes and --end-stubs, written to
"true scale/Wellington <name> roads.xml" (or that map's folder and name with --map) and "... railways.xml", each with a preview. The
railways are the same lines in every version, but they are built against that version's roads
where the two cross, so each version has its own pair of files; import both. The default files,
"true scale/Wellington roads.xml" and "railways.xml", are made by build_all.py as before and are
not touched here.

The versions, from the least road to the most:
  bare       no roads but the last 300 game metres of the primary version's roads at the map edge (SH1, SH2), for their outside
             connections, and the railways whole (asked for on 7 December 2026)
  starter    the motorways (with the trunk roads built as motorway) and their ramps, and the
             railways: the least needed to start a city
  primary    the starter plus the other trunk roads and the primary roads
  secondary  the above plus the secondary roads: the same classes as the default build, but with
             stubs at the main roads' loose ends
  tertiary   the above plus the tertiary roads
  residential  the above plus the local streets: OpenStreetMap's residential, unclassified and
             living_street ways, less those closed to cars (no service roads, tracks or paths)

Every version gets the stubs at the main roads' loose ends (make_networks.end_stubs), since
each leaves out the class of road the next one adds. The 1.5x map has no network build yet.
"""
import os, subprocess, sys, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VERSIONS = [
    ("bare", "motorway,trunk,primary"),
    ("starter", "motorway"),
    ("primary", "motorway,trunk,primary"),
    ("secondary", "motorway,trunk,primary,secondary"),
    ("tertiary", "motorway,trunk,primary,secondary,tertiary"),
    ("residential", "motorway,trunk,primary,secondary,tertiary,residential"),
]
EXTRA = {"bare": ["--edge-only", "300"]}     # bare: only the roads' last 300 game metres at the map edge
FRAME = ["--heightmap", "true scale/Wellington with roads.png", "--lat", "-41.27", "--lon", "174.82", "--scale", "1"]


def main(argv):
    argv = list(argv)
    frame, stem = FRAME, "true scale/Wellington"
    if "--map" in argv:
        k = argv.index("--map")
        sys.path.insert(0, os.path.join(ROOT, "scripts"))
        import maps
        m = maps.get(argv[k + 1])
        del argv[k:k + 2]
        frame, stem = ["--heightmap", os.path.relpath(m.land, ROOT)] + m.args(), m.rel
    wanted = argv or [n for n, _ in VERSIONS]
    unknown = set(wanted) - {n for n, _ in VERSIONS}
    if unknown:
        raise SystemExit(f"no such version: {', '.join(sorted(unknown))}; "
                         f"choose from {', '.join(n for n, _ in VERSIONS)}")
    todo = [(n, c) for n, c in VERSIONS if n in wanted]
    t0 = time.time()
    for k, (name, classes) in enumerate(todo, 1):
        print(f"=== version {k}/{len(todo)}: {name} ({classes}) ===", flush=True)
        subprocess.run([sys.executable, "-I", os.path.join(ROOT, "scripts", "make_networks.py")] + frame
                       + ["--out", f"{stem} {name}", "--classes", classes, "--end-stubs"] + EXTRA.get(name, []),
                       cwd=ROOT, check=True)
        print(flush=True)
    print(f"all done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1:])
