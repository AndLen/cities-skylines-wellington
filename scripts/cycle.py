"""One round of the build-and-check loop.

    python scripts/cycle.py            rebuild the network files, swap them into the game, check
    python scripts/cycle.py --no-build use the files as they are
    python scripts/cycle.py --no-game  rebuild only, and skip the game
    python scripts/cycle.py --uk       the same with the UK motorway build (make_networks.py
                                       --uk-motorways): "Wellington roads uk.xml" and
                                       "Wellington railways uk.xml"
    python scripts/cycle.py --map 1.5x the same for the 1.5x (or 1.75x) map: its own files, built
                                       on its own heightmap. The game must hold that map
                                       (other_map.py 1.5x); the cycle stops before touching the
                                       game if shots/other_map.json says it holds another one

Steps: rebuild the motorway and railway Move It files, remove every network piece these files
can make from the running game, build both files there, dump what the game made and run the
checker over it. The checker's report also goes to shots/check.json (shots/1.5x/check.json and
so on for the other maps).

Faster ways (the mod's fastclear and fastbuild, mod/Handlers_Fast.cs; untested in the game, so
the plain way stays the default):
    --fast              clear and build with fastclear and fastbuild, which feed the game the
                        pieces in a tidy spatial order
    --cluster N         fastbuild drains the game's updates every N segments (default 16)
    --norefresh         fastbuild drains the update marks but leaves the terrain flush to the
                        game's own rule (which merges neighbouring areas), instead of forcing one
                        after each drain; time both
    --box X0 Z0 X1 Z1   clear and rebuild only the pieces with an end, or the middle of their
                        ends, inside that box (game coordinates, metres), joining them to the
                        pieces left outside. Implies --fast. It first compares the files with
                        the record of what the game has (shots/built, written after a cycle
                        whose builds all went through cleanly, with no errors and, for a box,
                        nothing unmatched or joined at a different height), and stops if anything
                        outside the box has changed, since a box rebuild would leave the old piece
                        there; --force goes on anyway. The record is deleted at the start of every
                        clear, by game.py build and clear, and by push_terrain.py, so after any of
                        those, or a failed cycle, a box rebuild asks for a full cycle first.
    --time              wait after each clear and build until the game has finished the work,
                        and say how long each took (on with --fast and --box)
"""
import os
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game
import maps

ROOT = game.ROOT
PY = sys.executable
FILES = [os.path.join("true scale", "Wellington roads.xml"), os.path.join("true scale", "Wellington railways.xml")]
EXTRA = []
RECORD = game.BUILT
FAMILIES = ["Highway", "HighwayRamp", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway",
            "Basic Road", "Medium Road", "Large Road", "Large Road with Tree Median", "Oneway Road", "Large Oneway", "Large Oneway Road",
            "Small 4 Lane Road", "Small 3 Lane 1 Way Road", "Small 4 Lane 1 Way Road",
            "Twoway Bus Only Expressway", "Train Track"]
# the UK Road Project motorway pieces (make_networks.py --uk-motorways), cleared too so that a
# switch between the two builds leaves nothing behind
CONNECTED = ["Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway", "Two Lane Highway Twoway",
             "Four Lane Two Way Highway"]
UK_PACK = "1718180429.UKR-MW "
UK_PIECES = ["4L2W-24 L", "6L2W-30", "8L2W-36", "1L1W-9 Slip Road", "2L1W-12 Slip Road", "3L1W-15 Slip Road"]


def pieces(files=()):
    """Every piece name the build can use, so a clear removes the last build completely: the
    families, the UK pack's motorway pieces, and every piece used by the given built files and
    by both the default and the UK files, whichever exist (so a switch between the two builds
    leaves nothing behind)."""
    out = []
    for f in FAMILIES:
        out += [f, f + " Elevated", f + " Slope", f + " Tunnel", f + " Bridge"]
    out += ["HighwayRampElevated", "Basic Road Decoration Trees", "Basic Road Decoration Grass"]
    # and the connected pieces `game.py outside connect` lays from a motorway or railway end out
    # past the map edge. Its inner node is the build's end node, which a rebuild takes away, so
    # left in the game the piece is cut off from the new end: on 6 December check_lanes.py found
    # all six connections (SH1, SH2, the NIMT and the Hutt Valley line) joined to nothing, laid
    # on an earlier build whose ends were up to 20 m from the new ones. Clear them with the
    # network and connect again after the build.
    for f in CONNECTED:
        out += [f + " Connection", f + " Connection Elevated", f + " Barrier Connection"]
    out += ["Train Connection Track", "Train Connection Track Elevated"]
    for f in UK_PIECES:
        out += [UK_PACK + f + "_Data"] + [UK_PACK + f + v for v in (" E", " B", " S", " T")]
    # and every piece the built files use, so a piece added to the build later is cleared too
    # (Large Road with Tree Median was missed, and each rebuild stacked another copy of the
    # Kent and Cambridge Terrace boulevard)
    import re
    for f in list(files) + FILES + [f.replace(".xml", " uk.xml") for f in FILES]:
        path = os.path.join(ROOT, f)
        if os.path.exists(path):
            out += re.findall(r"<prefabName>([^<]+)</prefabName>", open(path, encoding="utf-8").read())
    return list(dict.fromkeys(out))


def step(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def options(argv):
    o = {"map": maps.TRUE, "uk": "--uk" in argv, "fast": "--fast" in argv, "box": None, "cluster": None, "time": "--time" in argv,
         "force": "--force" in argv, "refresh": "--norefresh" not in argv}
    if not o["refresh"]:
        o["fast"] = True
    if "--box" in argv:
        i = argv.index("--box")
        try:
            o["box"] = tuple(float(v) for v in argv[i + 1:i + 5])
        except ValueError:
            sys.exit("--box needs four numbers: X0 Z0 X1 Z1")
        if len(o["box"]) != 4:
            sys.exit("--box needs four numbers: X0 Z0 X1 Z1")
        o["fast"] = True
    if "--map" in argv:
        i = argv.index("--map")
        if i + 1 >= len(argv) or argv[i + 1] not in maps.NAMES:
            sys.exit("--map needs one of: " + ", ".join(maps.NAMES))
        o["map"] = argv[i + 1]
        if o["uk"] and o["map"] != maps.TRUE:
            sys.exit("the UK motorway build is for the true-scale map only")
    if "--cluster" in argv:
        o["cluster"] = int(argv[argv.index("--cluster") + 1])
        o["fast"] = True
    if o["fast"]:
        o["time"] = True
    return o


def record_built(files):
    """Keep a copy of the files now in the game, so a later box rebuild can see what changed."""
    os.makedirs(RECORD, exist_ok=True)
    for f in files:
        shutil.copyfile(os.path.join(ROOT, f), os.path.join(RECORD, os.path.basename(f)))


def box_check(files, box, force):
    """Stop a box rebuild that would leave changed pieces outside the box. Returns False to stop."""
    bad = False
    for f in files:
        old = os.path.join(RECORD, os.path.basename(f))
        if not os.path.exists(old):
            print(f"  no record of the {os.path.basename(f)} the game has (shots/built); run a full cycle first")
            bad = True
            continue
        out = game.changes_outside_box(old, os.path.join(ROOT, f), box)
        if out:
            bad = True
            print(f"  {len(out)} changed segments of {os.path.basename(f)} lie outside the box, for example:")
            for what, x, z in out[:8]:
                print(f"    {what} at x {x:.0f}, z {z:.0f}")
    if bad and not force:
        print("  stopping: widen the box, run a full cycle, or add --force")
        return False, bad
    return True, bad


def main(argv):
    t0 = time.time()
    o = options(argv)
    uk = o["uk"]
    m = maps.get(o["map"])
    if "--no-game" not in argv:
        game.require_map(m.name)     # before the build, so a long build isn't wasted
    if "--no-build" not in argv:
        step("rebuilding the network files" + ("" if m.is_true_scale else f" of the {m.name} map"))
        subprocess.run([PY, "-I", os.path.join(ROOT, "scripts", "make_networks.py"), "--heightmap",
                        os.path.relpath(m.land, ROOT)] + m.args() + ["--out", os.path.join(m.folder, m.stem)]
                       + (["--uk-motorways"] if uk else []), cwd=ROOT, check=True)
    if "--no-game" in argv:
        step(f"done in {time.time() - t0:.0f} s")
        return 0
    own = FILES if m.is_true_scale else [os.path.relpath(f, ROOT) for f in m.files]
    files = [f.replace(".xml", " uk.xml") for f in own] if uk else list(own)
    files += [e for e in EXTRA if os.path.exists(os.path.join(ROOT, e))]
    box = o["box"]
    mixed = False      # True when the game will match neither the record nor the new files
    if box:
        step(f"checking that every change since the last build lies in the box {box}")
        go, mixed = box_check(files, box, o["force"])
        if not go:
            return 2
    timings = []
    # from here until the builds are done the game matches no record
    game.forget_built()
    clean = True       # every build went through with no errors, and the box joined everything

    step("clearing the old network from the game" + (" inside the box" if box else ""))
    if o["fast"]:
        head = game.fast_head("fastclear", box=box)
        ans, t_ans, t_done = game.timed([head + " " + "|".join(pieces(files))], timeout=180, wait=True)
    elif o["time"]:
        ans, t_ans, t_done = game.timed(["clear " + "|".join(pieces(files))], timeout=180, wait=True)
    else:
        ans, t_ans, t_done = game.ok(game.send(["clear " + "|".join(pieces(files))], timeout=180)), None, None
    print(f"  removed {ans['segments']} segments")
    if o["time"]:
        game.report_fast(ans, t_ans, t_done, True)
        timings.append(("clear", t_done if t_done is not None else t_ans))

    for f in files:
        step(f"building {os.path.basename(f)} in the game" + (" inside the box" if box else ""))
        lines = game.build_lines(os.path.join(ROOT, f))
        if o["fast"]:
            lines[0] = game.fast_head("fastbuild", o["cluster"], box, o["refresh"])
        if o["time"]:
            ans, t_ans, t_done = game.timed(lines, timeout=300, wait=True)
        else:
            ans = game.ok(game.send(lines, timeout=300))
        print(f"  made {ans['nodes']} nodes and {ans['segments']} segments, {ans['errorCount']} errors")
        if ans["errorCount"] or ans.get("unmatched") or ans.get("moved"):
            clean = False
        for e in ans["errors"][:10]:
            print("    " + e)
        if o["time"]:
            game.report_fast(ans, t_ans, t_done, True)
            timings.append((os.path.basename(f), t_done if t_done is not None else t_ans))
    if timings:
        step("times until the game had finished: " + ", ".join(f"{n} {t:.1f} s" for n, t in timings)
             + f", {sum(t for _, t in timings):.1f} s in all")
    if mixed:
        print("  the game now matches neither the old files nor the new ones, so there is no record "
              "of it (shots/built); the next box rebuild needs a full cycle first")
    elif not clean:
        print("  the game does not quite match the files (errors, or box joins that missed or moved), so "
              "there is no record of it (shots/built); the next box rebuild needs a full cycle first")
    else:
        record_built(files)

    if not box:
        print("  outside connections were cleared with the network: python scripts/game.py outside plan, "
              "then outside connect, joins the motorway and railway ends to the map edge again")
    step("dumping the network")
    subprocess.run([PY, os.path.join(ROOT, "scripts", "game.py"), "dump"], cwd=ROOT, check=True)
    step("checking it")
    subprocess.run([PY, os.path.join(ROOT, "scripts", "check_net.py"), os.path.join(game.SHOTS, "dump.json"),
                    "--map", m.name], cwd=ROOT)
    step(f"done in {time.time() - t0:.0f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
