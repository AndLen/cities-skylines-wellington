"""Talk to the running game through the Wellington Bridge mod.

    python scripts/game.py ping                     what the game is doing
    python scripts/game.py prefabs [text]           network pieces whose name contains text
    python scripts/game.py dump [file.json]         every node and segment in the game
    python scripts/game.py lanes [file.json]        which car lanes join which at every node, as the
                                                    game's path finder works them out (default
                                                    shots/lanes.json; check_routes.py --lanes reads it)
    python scripts/game.py netinfo                  terrain settings of every road and rail piece, to shots/netinfo.json
    python scripts/game.py shot x z [dist] [yaw] [pitch] [name] [borders]
                                                    move the camera and save a screenshot; the map
                                                    tile borders are hidden unless borders is given
    python scripts/game.py build file.xml           build a Move It file's network directly
    python scripts/game.py clear "Prefab A|Prefab B"   remove segments of those pieces
        Both take --fast to use the mod's fastbuild and fastclear (mod/Handlers_Fast.cs), which
        feed the game the pieces in a tidy spatial order; --cluster N (fastbuild drains the
        game's updates every N segments, default 16, 0 for once at the end); --norefresh;
        --box X0 Z0 X1 Z1 (implies --fast) to clear or build only the pieces with an end, or the
        middle of their ends, in that box; and --time, which waits until the game has finished
        the work (the settle command) and says how long it took.
    python scripts/game.py settle                   wait until the game has no network or terrain
                                                    update pending, and say how long that took
    python scripts/game.py plant [files or folders] plant tree batches (default cache/trees, or
                                                    cache/trees/<map> when the game holds another
                                                    map); refuses batches made for another map
    python scripts/game.py fps [N]                  limit the game to N frames a second to save
                                                    power (0 takes the limit off)
    python scripts/game.py outside list             the game's outside connections, and its count of
                                                    incoming and outgoing ones of each kind
    python scripts/game.py outside plan [gap] [options] [node ids]
                                                    what connect would do, changing nothing
    python scripts/game.py outside connect [gap] [options] [node ids]
                                                    extend motorway and railway ends straight out past
                                                    the map edge and make them outside connections,
                                                    the last segment the piece's connected version
                                                    as the road tool makes it. Without ids it takes
                                                    every motorway, ramp or railway dead end within
                                                    gap metres of the edge (default 200m; write the
                                                    gap with an m, as in 250m). With ids, any piece.
                                                    Options: nospread (leave a motorway's two
                                                    carriageways crowded at the edge instead of
                                                    pushing them apart), noforce (don't make a
                                                    connection building the game refused for
                                                    overlapping), keep (keep an end that got no
                                                    building instead of taking it away again)
    python scripts/game.py outside undo [segment ids]
                                                    remove segments connect made (it prints their ids)
    python scripts/game.py save [overwrite] [name]  save the map from the Map Editor into the game's
                                                    Maps folder, as the editor's autosave does
                                                    (default name "Wellington" and the date and
                                                    time). An existing name needs overwrite, and
                                                    the old file is copied aside to .bak first.
                                                    See mod/Handlers_Save.cs.
    python scripts/game.py paint [--keep] [files or folders]
                                                    send the ground paint and resource batches
                                                    (default cache/paint, or cache/paint/<map> when
                                                    the game holds another map, from make_paint.py)
                                                    in order, refusing batches made for another
                                                    map. First it clears ore, oil, sand and
                                                    fertility and every surface, unless --keep;
                                                    forest only ever goes up, so forest the game
                                                    has from its trees stays.
    python scripts/game.py paintclear [resources|surface|forest|all]
                                                    clear the paint: resources (ore, oil, sand,
                                                    fertility), surface (every surface layer),
                                                    forest (set back to what the trees give), or
                                                    all three (the default)
    python scripts/game.py paintstat                how many cells of each resource and surface
                                                    the game has, and their sums
    python scripts/game.py paintsaved               what the bridge saved with the map and painted
                                                    back on load in this run of the game (needs the
                                                    bridge from build_mod.py and a game restart; see
                                                    mod/Bridge_PaintSave.cs), the entry the map in
                                                    memory holds, and what a save would write now
    python scripts/game.py surfacelayer [on|off|status]
                                                    carry the painted surface (gravel, ruined
                                                    ground) into the city's bought tiles, which
                                                    otherwise never show it, or stop; redraws the
                                                    map. paint turns it on by itself.
    python scripts/game.py surfaceredraw            redraw the ground's painted surface everywhere
    python scripts/game.py stationinfo [text]       train station buildings the game has, with
                                                    their size and own track; saved to
                                                    cache/station_prefabs.json
    python scripts/game.py station "Prefab" x z dx dz [side=left|right|any] [anchor=centre|end]
                                   [margin=M] [width=W] [dry]
                                                    place a station so its track runs through x z
                                                    in direction dx dz, taking out the line along
                                                    it and joining its track ends to the line
                                                    (see mod/Handlers_Stations.cs); dry changes
                                                    nothing. make_stations.py --place does every
                                                    station in its plan.
    python scripts/game.py stationremove id         remove a station building made that way
    python scripts/game.py buildingsnear X Z R      list the buildings within R metres of X Z, with their ids
    python scripts/game.py validate [box x0 z0 x1 z1] [--batch N] [--out file.json]
                                                    REPORT ONLY: ask the game's own road tool
                                                    checks what they would have refused, for every
                                                    segment (or those whose middle is in the box),
                                                    in batches of N segment ids (default 1024), and
                                                    write the list to shots/validate.json. Changes
                                                    nothing. scripts/validate_report.py sums it up.
                                                    Needs mod/Handlers_Validate.cs (build_mod.py
                                                    --handlers).
    python scripts/game.py serviceinfo [text]       service and landmark buildings the game has
                                                    (schools, hospitals, parks, monuments...), with
                                                    their size, AI and DLC; saved to
                                                    cache/service_prefabs.json for make_services.py
    python scripts/game.py service "Prefab" x z angle [dry] [force] [clear]
                                                    place one service building with its centre at x z
                                                    (see mod/Handlers_Services.cs); make_services.py
                                                    --place does every place in its plan, and --undo
                                                    takes them away
    python scripts/game.py harbourinfo [text]       harbour, ferry and airport buildings and the ship,
                                                    ferry and airplane path pieces the game has, with
                                                    sizes and own paths; saved to
                                                    cache/harbour_prefabs.json for make_harbour.py
    python scripts/game.py harbourlist              the harbour, ferry and airport buildings in the
                                                    game, whether their docks and runway ends link to
                                                    a path, and the count of each kind of path piece
                                                    (mod/Handlers_Harbour.cs; make_harbour.py --place
                                                    places them)
    python scripts/game.py terraindump [final|raw] [file.npy]
                                                    save the game's ground (final, the default, is
                                                    what it shows; raw is the heightmap's copy) as
                                                    a numpy array of metres, south row first, in a
                                                    few seconds (default shots/terrain_dump.npy).
                                                    Needs the handlers from build_mod.py --handlers
                                                    (mod/Handlers_TerrainDump.cs). With a sample
                                                    count instead of a file name (terraindump
                                                    final check 200) it also reads that many random
                                                    cells with terrainget and says if any differ.
    python scripts/game.py median [on|off|status|apply|restore|dump|defaults] [key=value ...]
                                                    the concrete median on SH1 and SH2's two-way UK
                                                    motorway pieces (mod/Handlers_Median.cs): on
                                                    writes a marker into the map, which goes into
                                                    the file at the next save (and into a city
                                                    started from it), and gives the pieces a single
                                                    concrete barrier in place of the grass and
                                                    rails now; off takes the marker out and puts
                                                    the pack's median back; apply and restore do
                                                    the same without the marker, to try settings;
                                                    status says what is changed; dump [text]
                                                    writes what the pieces are made of to
                                                    shots/median_dump.json. Settings (median
                                                    defaults lists them) such as narrow=0.75 or
                                                    uv=flat are kept in the marker; "on reset"
                                                    starts again from the defaults. The bridge
                                                    (mod/Bridge_Median.cs, needs a restart) applies
                                                    it when a map or city with the marker loads.
    python scripts/game.py medians [set [file.json]|off|draw|stop|status] [dist=N]
                                                    the concrete median wall on SH1 and SH2 in the
                                                    default build, drawn by the mod along the paths
                                                    from medians.py (mod/Handlers_Medians.cs); the
                                                    pieces are not changed. set sends the paths
                                                    (default "true scale/Wellington medians.json"),
                                                    stores them in the map (saved with it, and
                                                    passed to a city started from it) and draws
                                                    them; off takes them out and stops; draw and
                                                    stop do the same without touching the map;
                                                    status says what is stored and how many draw
                                                    calls the last frame made. dist=N draws pieces
                                                    within N m of the camera (default 2000). The
                                                    bridge draws them when a map or city with them
                                                    loads (through mod/Bridge_Median.cs).
    python scripts/game.py nodectl near X Z [R]     nodes within R m (default 40) with their segments
                                                    and any Node Controller data
    python scripts/game.py nodectl get N [N ...]    Node Controller's XML for those nodes
    python scripts/game.py nodectl set N key=value ...
                                                    change a node through the Node Controller
                                                    Renewal mod: T=Custom (or Bend, Stretch, ...),
                                                    and SEG.key=value for a segment end, SEG a
                                                    segment id or * for all, key offset, rotate,
                                                    shift, slope, twist, stretch, deltaheight,
                                                    nomarkings, nodeless, collision, followslope,
                                                    mode (or the XML codes O, RA, S, ...)
    python scripts/game.py nodectl reset N [N ...]  give the nodes back to the game's defaults
    python scripts/game.py nodectl apply [FILE]     put the lane-split settings make_networks.py wrote
                                                    (default true scale/Wellington nodectl.json)
    python scripts/game.py nodectl sides N           each segment end's outer lane edges at N, as Node
                                                    Controller's align tool works them out
    python scripts/game.py nodectl saved            the Node Controller data the map holds from its
                                                    last save or load. See mod/Handlers_NodeCtl.cs.
    python scripts/game.py newgame "MAP NAME" "CITY NAME" [right|map] [nomoney] [nounlock] [--timeout N] [--no-wait]
                                                    start a new city from a saved map, as New Game
                                                    does, and wait until it has loaded (up to N
                                                    seconds, default 900). It drives on the left
                                                    unless right is given (map keeps the map's own
                                                    setting), and has the game's Unlimited Money
                                                    and Unlock All mods on unless nomoney or
                                                    nounlock is given. Works from the main menu
                                                    too, which is where a city with 81 Tiles 2 has
                                                    to start. Anything unsaved in the loaded map or
                                                    city is lost. See mod/Handlers_City.cs.
    python scripts/game.py loadgame "SAVE NAME" [--timeout N] [--no-wait]
                                                    load a saved city, as Load Game does, and wait
                                                    until it has loaded
    python scripts/game.py editmap "MAP NAME" [force] [--timeout N] [--no-wait]
                                                    open a saved map in the Map Editor, as its Load
                                                    Map does, and wait until it has loaded: the way
                                                    back from a city. The sea level, the saved paint
                                                    and the median paths come back with the map; the
                                                    fine ground from detailpatch does not. Refused
                                                    while 81 Tiles 2 is at work unless force is given
    python scripts/game.py unlockall                buy every map tile for nothing: 81 with 81
                                                    Tiles 2 at work, 25 otherwise
    python scripts/game.py money [N]                set the city's cash to N, or report it
    python scripts/game.py transportline FILE.json [N|NAME|bus|train|all] [dry] [radius=R] [wait=S]
    python scripts/game.py transportline TYPE [name=NAME] [color=RRGGBB] [radius=R] [wait=S] [dry] x z [x z ...]
                                                    lay a public transport line in a city, as the
                                                    Transport tool does: TYPE is train, bus, metro,
                                                    tram or ferry, and each x z is a stop, in order.
                                                    Every point is snapped to the stop the tool
                                                    would give for a click there (a station's
                                                    platform, or the middle of a street piece on the
                                                    side the point is on), within R metres (default
                                                    60), and the line closes back to its first stop.
                                                    It then waits up to S seconds (default 60) for
                                                    the game to find the paths, and says where each
                                                    stop landed, which have no path on to the next,
                                                    which could not be placed and which depots can
                                                    send vehicles. FILE.json is make_lines.py's plan
                                                    (N or part of a name picks a line; bus or train
                                                    sends every line of that type; all sends every
                                                    one) or one line: {"type", "name",
                                                    "color", "stops": [{"x", "z", "label"}]}. dry
                                                    snaps the points and makes nothing. The whole
                                                    answer goes to shots/transportline.json. See
                                                    mod/Handlers_Transit.cs.
    python scripts/game.py transportlines [ID]      the city's lines: id, type, name, stops,
                                                    vehicles and the depots that serve them; with
                                                    an id, that line's stops too
    python scripts/game.py transportremove ID|all [TYPE]
                                                    take away one line, or all (of TYPE)

Resources (mod commands resourceset, resourceget, resourceclear, forestfromtrees) are saved with
the map. Surfaces (surfaceset, surfaceget, surfaceclear) are not: the base game never saves
painted ground, so they go when the game is restarted and have to be sent again (paint --keep
with the surface files). See mod/Handlers_Paint.cs.

The game must be running with a map or city loaded and the mod enabled (ping, fps, newgame, loadgame and
editmap also work in the main menu). Screenshots go to the shots folder in this project, which
git ignores.
"""
import json
import math
import os
import sys
import time
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIDGE = os.path.join(os.environ["LOCALAPPDATA"], "Colossal Order", "Cities_Skylines", "WellingtonBridge")
INBOX = os.path.join(BRIDGE, "inbox")
OUTBOX = os.path.join(BRIDGE, "outbox")
SHOTS = os.path.join(ROOT, "shots")
# copies of the Move It files the game's network was last built from in full (cycle.py writes
# them); a box rebuild trusts them to say what the game has outside the box
BUILT = os.path.join(SHOTS, "built")
# which map other_map.py has put into the game; no file means the true-scale map
OTHER_MAP = os.path.join(SHOTS, "other_map.json")


def map_in_game():
    """The map the game holds, as other_map.py last left it: "true scale" unless it has put the
    1.5x or 1.75x map in and not restored the true-scale one since."""
    if not os.path.exists(OTHER_MAP):
        return "true scale"
    with open(OTHER_MAP, encoding="utf-8") as fh:
        return json.load(fh)["map"]


def require_map(name):
    """Stop unless the game holds the named map, so a script never builds one map's network
    on another map's land."""
    held = map_in_game()
    if held != name:
        how = "other_map.py --restore" if name == "true scale" else f"other_map.py {name}"
        why = "shots/other_map.json" if os.path.exists(OTHER_MAP) else "no shots/other_map.json"
        raise SystemExit(f"the game holds the {held} map ({why}), not {name}; run {how} first")


def batch_files(kind, rest, script):
    """The plant or paint batches to send (kind "trees" or "paint"), from the files and folders
    in rest (a folder means every .txt in it, sorted) or by default the folder that
    make_trees.py or make_paint.py (script) writes for the map the game holds: cache/<kind> for
    the true-scale map, cache/<kind>/<map> for another. Stops unless the game holds the map the
    batches were made for: the one the map.json beside them names (the scripts write one for
    every map but the true-scale one), else the true-scale map."""
    import glob
    held = map_in_game()
    default = os.path.join(ROOT, "cache", kind) if held == "true scale" else os.path.join(ROOT, "cache", kind, held)
    if not rest and not os.path.isdir(default):
        raise SystemExit(f"no {kind} batches for the {held} map in {os.path.relpath(default, ROOT)}: run "
                         f"scripts/{script}" + ("" if held == "true scale" else f" --map {held}") + " first")
    files = []
    for r in rest or [default]:
        files += sorted(glob.glob(os.path.join(r, "*.txt"))) if os.path.isdir(r) else [r]
    made_for = set()
    for f in files:
        marker = os.path.join(os.path.dirname(os.path.abspath(f)), "map.json")
        if os.path.exists(marker):
            with open(marker, encoding="utf-8") as fh:
                made_for.add(json.load(fh)["map"])
        else:
            made_for.add("true scale")
    if len(made_for) > 1:
        raise SystemExit(f"these {kind} batches are for more than one map ({', '.join(sorted(made_for))}); "
                         "send one map's at a time")
    for name in made_for:
        require_map(name)
    return files


def forget_built(why=None):
    """Delete the record of what network the game has, after anything that may make the game
    differ from it (a build or clear by hand, a terrain push, a build with errors). The next box
    rebuild then asks for a full cycle first."""
    gone = False
    if os.path.isdir(BUILT):
        for f in os.listdir(BUILT):
            p = os.path.join(BUILT, f)
            if os.path.isfile(p):
                os.remove(p)
                gone = True
    if gone and why:
        print(f"  {why}; removed the record of the built network (shots/built), so the next box "
              "rebuild needs a full cycle first", flush=True)
NODE_TYPE, SEGMENT_TYPE = 0x05000000, 0x06000000


def send(lines, timeout=60):
    """Send one command (a list of lines) and return the game's answer as a dict."""
    os.makedirs(INBOX, exist_ok=True)
    os.makedirs(OUTBOX, exist_ok=True)
    name = f"{time.strftime('%Y%m%d_%H%M%S')}_{time.perf_counter_ns() % 10**9:09d}"
    tmp = os.path.join(INBOX, name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp, os.path.join(INBOX, name + ".cmd"))
    out = os.path.join(OUTBOX, name + ".out")
    end = time.time() + timeout
    while time.time() < end:
        if os.path.exists(out):
            # the game may still be writing it: Windows then refuses the file, or it is cut short
            # (a survey shot stopped the overnight run on 8 December 2026); try again for a while
            try:
                with open(out, encoding="utf-8") as fh:
                    ans = json.load(fh)
                os.remove(out)
                return ans
            except (PermissionError, json.JSONDecodeError):
                if time.time() > end - 0.5:
                    raise
                time.sleep(0.2)
                continue
        time.sleep(0.1)
    cmd = os.path.join(INBOX, name + ".cmd")
    if os.path.exists(cmd):
        os.remove(cmd)
        raise TimeoutError("the game did not pick up the command: is it running with a map loaded and the mod on?")
    raise TimeoutError("the game picked up the command but did not answer in time")


def ok(ans):
    if not ans.get("ok"):
        sys.exit("game says: " + str(ans.get("error")))
    return ans


def terraindump(which="final", path=None):
    """The game's terrain heights as a (1081, 1081) float array of metres, south row first.

    which is "final" (the ground the game shows) or "raw" (the heightmap's copy). Uses the mod's
    terraindump command, which writes the array to a file in one go. Returns None if the game's
    handlers are too old to know the command (install with build_mod.py --handlers), so the
    caller can fall back to terrainget. The file is checked against the sum and hash the game
    reports."""
    import numpy as np
    path = path or os.path.join(BRIDGE, f"terraindump_{which}.raw")
    ans = send([f"terraindump {which}", path], timeout=120)
    if not ans.get("ok"):
        if "unknown command" in str(ans.get("error")):
            return None
        sys.exit("game says: " + str(ans.get("error")))
    with open(ans["path"], "rb") as fh:
        data = fh.read()
    res = ans["resolution"]
    if len(data) != ans["bytes"] or len(data) != res * res * 2:
        sys.exit(f"terraindump file is {len(data)} bytes, the game wrote {ans['bytes']}")
    raw = np.frombuffer(data, dtype="<u2")
    h = 2166136261
    for b in data:
        h = ((h ^ b) * 16777619) & 0xFFFFFFFF
    if int(raw.sum(dtype=np.int64)) != ans["sum"] or h != ans["fnv1a"]:
        sys.exit("terraindump file does not match the game's checksum")
    return raw.reshape(res, res).astype(np.float64) / 64.0


def shot(x, z, dist=600, yaw=0, pitch=90, name=None, borders=False, super_size=1, path=None, noon=False, clear=False,
         full=False):
    """super_size 2 to 4 saves the picture that many times the screen's size each way; path
    saves it there instead of in the shots folder. The picture is kept as a JPEG of agent size
    (shrink_shots.py) and that path is returned; full=True keeps the full PNG, for pictures made
    for the user to look at (map_views.py)."""
    os.makedirs(SHOTS, exist_ok=True)
    name = name or f"shot_{int(x)}_{int(z)}_{int(dist)}"
    path = path or os.path.join(SHOTS, name + ".png")
    ok(send([f"shot {x} {z} {dist} {yaw} {pitch} {path}" + (" borders" if borders else "")
             + (f" super={int(super_size)}" if super_size > 1 else "") + (" noon" if noon else "") + (" clear" if clear else "")], timeout=120))
    # the Map Editor's bottom bar stays on screen whatever the mod does, so crop it off
    from PIL import Image
    img = Image.open(path)
    img.crop((0, 0, img.width, int(img.height * 0.893))).save(path)
    if full:
        return path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import shrink_shots
    shrink_shots.one(path)
    return path[:-4] + ".jpg"


def settle(timeout=600):
    """Wait until the game has worked through every pending network and terrain update.

    Sends the mod's settle command until it says nothing is pending. Returns the last answer,
    or None if the game's handlers do not know settle yet (build_mod.py --handlers)."""
    end = time.time() + timeout
    while True:
        ans = send(["settle"], timeout=max(30, end - time.time()))
        if not ans.get("ok"):
            if "unknown command" in str(ans.get("error")):
                return None
            sys.exit("game says: " + str(ans.get("error")))
        if not ans["pending"] or time.time() > end:
            return ans


def wait_for_city(city, game_id=None, timeout=900):
    """Wait until the game says it is in a city called city (and, for a new one, with the id the
    newgame command gave it), polling ping. Returns the last ping, or stops at the timeout."""
    return wait_for_ping(lambda p: p["mode"] == "Game" and p.get("city") == city
                         and game_id in (None, p.get("gameId")), "the city", timeout)


def wait_for_ping(loaded, what, timeout=900):
    """Poll ping until loaded(answer) is true, saying each change of mode. Returns that ping, or
    stops at the timeout."""
    t0 = time.time()
    last, said = None, None
    while time.time() - t0 < timeout:
        try:
            last = send(["ping"], timeout=10)
        except (TimeoutError, json.JSONDecodeError):
            last = None        # the game is too busy loading to look at the inbox
        mode = last.get("mode") if last and last.get("ok") else "no answer"
        if mode != "no answer" and loaded(last):
            return last
        if mode != said:
            print(f"  {time.time() - t0:5.0f} s: {mode}", flush=True)
            said = mode
        time.sleep(2)
    sys.exit(f"{what} had not loaded after {timeout} s; the last ping said {json.dumps(last)}")


def note_loaded_map(saved_name):
    """Set shots/other_map.json from the name of the saved map just loaded ("Wellington 1.5x
    residential 3" is the 1.5x map), so the scripts that check which map the game holds agree
    with it. A name that is none of ours leaves the file alone and says so."""
    if os.path.dirname(os.path.abspath(__file__)) not in sys.path:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))     # run with python -I
    import maps
    # the Workshop maps are shown as "Wellington NZ 1.5x all streets" (map_ready.py)
    saved_name = (saved_name or "").replace("Wellington NZ ", "Wellington ", 1)
    fits = [m for m in maps.MAPS.values() if saved_name.startswith(m.stem)]
    if not fits:
        if os.path.exists(OTHER_MAP):
            print(f"  shots/other_map.json still says the game holds the {map_in_game()} map; check that is the one loaded")
        return
    m = max(fits, key=lambda m: len(m.stem))
    if map_in_game() != m.name:
        print(f"  shots/other_map.json now says the game holds the {m.name} map (it said {map_in_game()})")
        os.makedirs(SHOTS, exist_ok=True)
        with open(OTHER_MAP, "w", encoding="utf-8") as fh:
            json.dump({"map": m.name}, fh)


def edit_map(name, rest):
    """Send editmap and, unless --no-wait is in rest, wait until the Map Editor has the map."""
    timeout = float(rest[rest.index("--timeout") + 1]) if "--timeout" in rest else 900
    ans = ok(send(["editmap force" if "force" in rest else "editmap", name], timeout=60))
    # the game no longer has the network shots/built describes
    forget_built("another map is being loaded")
    if "--no-wait" in rest:
        print(f"Loading {ans['map']} into the Map Editor; not waiting")
        return ans
    print(f"Loading {ans['map']} into the Map Editor from {ans['from']}", flush=True)
    t0 = time.time()
    last = wait_for_ping(lambda p: p["mode"] == "MapEditor" and p.get("mapPackage") == ans["mapPackage"],
                         "the map", timeout)
    print(f"{ans['map']} is in the Map Editor after {time.time() - t0:.0f} s: invertTraffic "
          f"{last['invertTraffic']}, {last['segments']} segments, {'paused' if last['paused'] else 'running'}")
    print("  the fine ground from detailpatch is not kept by a load: run detailpatch again if a check needs it")
    note_loaded_map(ans["map"])
    return ans


def start_city(lines, rest):
    """Send newgame or loadgame and, unless --no-wait is in rest, wait for the city. Returns the
    command's answer."""
    timeout = 900
    if "--timeout" in rest:
        timeout = float(rest[rest.index("--timeout") + 1])
    ans = ok(send(lines, timeout=60))
    if ans.get("published") is False:
        print("  the map was saved without Publish, so the game's own New Game list would not show it")
    for k in ("unlimitedMoney", "unlockAll"):
        if k in ans:
            print(f"  {k}: {ans[k]}")
    if ans.get("eightyOneTiles") == "on" and ans["from"] != "MainMenu":
        print(f"  81 Tiles 2 is on but the load started from {ans['from']}: it only sets itself up "
              "for a city started from the main menu")
    if "--no-wait" in rest:
        print(f"Loading {ans['city']}; not waiting")
        return ans
    print(f"Loading {ans['city']} from {ans['from']}", flush=True)
    t0 = time.time()
    last = wait_for_city(ans["city"], ans.get("gameId"), timeout)
    print(f"{last['city']} is loaded after {time.time() - t0:.0f} s: map {last['map']}, "
          f"invertTraffic {last['invertTraffic']}, {last['tiles']} of {last['tileGrid']} tiles, "
          f"{last['segments']} segments, {'paused' if last['paused'] else 'running'}")
    note_loaded_map(last.get("map"))
    return ans


def timed(lines, timeout=300, wait=True):
    """Send a command and, with wait, settle after it. Returns (answer, seconds to the answer,
    seconds until the game had finished the work, or None if it could not tell)."""
    t0 = time.perf_counter()
    ans = ok(send(lines, timeout=timeout))
    t1 = time.perf_counter() - t0
    if not wait:
        return ans, t1, None
    st = settle()
    return ans, t1, (time.perf_counter() - t0 if st is not None else None)


def fast_head(cmd, cluster=None, box=None, refresh=True):
    """The first line of a fastbuild or fastclear command."""
    head = [cmd]
    if cluster is not None and cmd == "fastbuild":
        head += ["cluster", str(int(cluster))]
    if box:
        head += ["box"] + [f"{v:g}" for v in box]
    if not refresh and cmd == "fastbuild":
        head.append("norefresh")
    return " ".join(head)


def box_picks(a, b, box):
    """The rule the mod's fastclear and fastbuild use with a box: either end, or the middle of
    the two ends, inside it. a and b are (x, y, z); box is (x0, z0, x1, z1)."""
    x0, x1 = sorted((box[0], box[2]))
    z0, z1 = sorted((box[1], box[3]))
    inside = lambda x, z: x0 <= x <= x1 and z0 <= z <= z1
    return inside(a[0], a[2]) or inside(b[0], b[2]) or inside((a[0] + b[0]) / 2, (a[2] + b[2]) / 2)


def segment_signatures(xml_path):
    """Each segment of a Move It file as a tuple that changes if anything the build sends for it
    changes (piece, direction, curve, and both nodes' place, piece and Underground or OnGround
    mark), with its two end positions. Used to see what a box rebuild would miss."""
    tree = ET.parse(xml_path)
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    vec = lambda e: tuple(round(float(e.find(k).text), 2) for k in ("x", "y", "z"))
    nodes, out = {}, []
    states = tree.getroot().findall("state")
    for s in states:
        if s.get(xsi) == "NodeState":
            flags = (s.find("flags").text or "").split()
            place = "U" if "Underground" in flags else ("G" if "OnGround" in flags else "E")
            nodes[int(s.find("id").text) & 0xFFFFFF] = (vec(s.find("position")), s.find("prefabName").text, place)
    for s in states:
        if s.get(xsi) != "SegmentState":
            continue
        A, B = nodes[int(s.find("startNodeId").text)], nodes[int(s.find("endNodeId").text)]
        inv = (s.find("invert").text or "").strip().lower() == "true"
        out.append(((s.find("prefabName").text, inv, vec(s.find("position")), A, B), A[0], B[0]))
    return out


def changes_outside_box(old_xml, new_xml, box):
    """Segments that differ between two Move It files and that a box rebuild would not pick, as
    (what, x, z) with what "gone" or "new". Empty means the box covers every change."""
    from collections import Counter
    old, new = segment_signatures(old_xml), segment_signatures(new_xml)
    co, cn = Counter(s[0] for s in old), Counter(s[0] for s in new)
    pos = {s[0]: (s[1], s[2]) for s in old + new}
    res = []
    for what, diff in (("gone", co - cn), ("new", cn - co)):
        for sig in diff:
            a, b = pos[sig]
            if not box_picks(a, b, box):
                res.append((what, (a[0] + b[0]) / 2, (a[2] + b[2]) / 2))
    return res


def fast_options(rest):
    """Pull --fast, --cluster N, --box X0 Z0 X1 Z1, --norefresh and --time out of the arguments."""
    fo = {"fast": False, "cluster": None, "box": None, "refresh": True, "time": False}
    out, i = [], 0
    while i < len(rest):
        r = rest[i]
        if r == "--fast":
            fo["fast"] = True
        elif r == "--cluster":
            fo["cluster"], fo["fast"] = int(rest[i + 1]), True
            i += 1
        elif r == "--box":
            fo["box"], fo["fast"] = tuple(float(v) for v in rest[i + 1:i + 5]), True
            i += 4
        elif r == "--norefresh":
            fo["refresh"], fo["fast"] = False, True
        elif r == "--time":
            fo["time"] = True
        else:
            out.append(r)
        i += 1
    return fo, out


def report_fast(ans, t_ans, t_done, waited):
    """Print the timings of a build or clear, and the box rebuild's join counts."""
    parts = [f"answered after {t_ans:.1f} s"]
    if waited:
        parts.append("the game's handlers have no settle command" if t_done is None
                     else f"finished after {t_done:.1f} s")
    if "ms" in ans:
        parts.append(f"{ans['ms'] / 1000:.1f} s inside the action")
    if "msMake" in ans:
        parts.append(f"making {ans['msMake'] / 1000:.1f} s, draining {ans['msDrain'] / 1000:.1f} s "
                     f"in {ans['drains']} drains, terrain {ans['msRefresh'] / 1000:.1f} s")
    print("  " + "; ".join(parts), flush=True)
    if ans.get("box") and "reused" in ans:
        print(f"  box: {ans['picked']} segments picked, {ans['reused']} nodes joined to ones in the game, "
              f"{ans['unmatched']} unmatched outside the box, {ans['moved']} joined at a different height")
        if ans["unmatched"]:
            print("  warning: some pieces end in the air at the box edge; widen the box and rebuild it")


def build_lines(xml_path):
    """Turn a Move It file into build commands."""
    tree = ET.parse(xml_path)
    xsi = "{http://www.w3.org/2001/XMLSchema-instance}type"
    vec = lambda e: tuple(float(e.find(k).text) for k in ("x", "y", "z"))
    lines, nodes = ["build"], {}
    states = tree.getroot().findall("state")
    for s in states:
        if s.get(xsi) != "NodeState":
            continue
        idx = int(s.find("id").text) & 0xFFFFFF
        x, y, z = vec(s.find("position"))
        nodes[idx] = (x, y, z)
        lines.append(f"N {idx} {x:.3f} {y:.3f} {z:.3f} {s.find('prefabName').text}")
        flags = (s.find("flags").text or "").split()
        place = "U" if "Underground" in flags else ("G" if "OnGround" in flags else "E")
        lines.append(f"P {idx} {place}")
    for s in states:
        if s.get(xsi) != "SegmentState":
            continue
        a, b = int(s.find("startNodeId").text), int(s.find("endNodeId").text)
        mx, my, mz = vec(s.find("position"))
        A, B = nodes[a], nodes[b]

        def direction(P):
            dx, dz = mx - P[0], mz - P[2]
            L = math.hypot(dx, dz) or 1.0
            return dx / L, dz / L
        sd, ed = direction(A), direction(B)
        inv = "1" if (s.find("invert").text or "").strip().lower() == "true" else "0"
        lines.append(f"S {a} {b} {inv} {sd[0]:.5f} 0 {sd[1]:.5f} {ed[0]:.5f} 0 {ed[1]:.5f} {s.find('prefabName').text}")
    return lines


def main(argv):
    if not argv:
        sys.exit(__doc__)
    cmd, rest = argv[0], argv[1:]
    if cmd == "ping":
        print(json.dumps(send(["bridge"]), indent=1))
        print(json.dumps(send(["ping"]), indent=1))
    elif cmd == "prefabs":
        for p in ok(send(["prefabs " + " ".join(rest)]))["prefabs"]:
            print(f"{p['name']:45s} {p['ai'] or '':22s} lanes {p['forwardLanes']}+{p['backwardLanes']}  half width {p['halfWidth']}")
    elif cmd == "dump":
        ans = ok(send(["dump"], timeout=120))
        out = rest[0] if rest else os.path.join(SHOTS, "dump.json")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(ans, fh)
        print(f"{len(ans['nodes'])} nodes and {len(ans['segments'])} segments written to {out}")
    elif cmd == "lanes":
        ans = ok(send(["lanes"], timeout=180))
        out = rest[0] if rest else os.path.join(SHOTS, "lanes.json")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(ans, fh)
        print(f"{len(ans['nodes'])} nodes, {len(ans['segments'])} road segments and "
              f"{sum(len(n['links']) for n in ans['nodes'])} lane links written to {out}")
    elif cmd == "netinfo":
        ans = ok(send(["netinfo"], timeout=120))
        out = rest[0] if rest else os.path.join(SHOTS, "netinfo.json")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        with open(out, "w", encoding="utf-8") as fh:
            json.dump(ans, fh, indent=1)
        print(f"{len(ans['prefabs'])} pieces written to {out}")
    elif cmd == "shot":
        nums = [float(v) for v in rest[:5]]
        print(shot(*nums, name=rest[5] if len(rest) > 5 else None, borders="borders" in rest[6:]))
    elif cmd == "build":
        fo, rest = fast_options(rest)
        forget_built("a build by hand")
        lines = build_lines(rest[0])
        if fo["fast"]:
            lines[0] = fast_head("fastbuild", fo["cluster"], fo["box"], fo["refresh"])
        print(f"Sending {sum(l.startswith('N') for l in lines)} nodes and {sum(l.startswith('S') for l in lines)} segments"
              + (f" as {lines[0]}" if fo["fast"] else ""))
        ans, t_ans, t_done = timed(lines, timeout=300, wait=fo["time"])
        print(f"Made {ans['nodes']} nodes and {ans['segments']} segments, {ans['errorCount']} errors")
        for e in ans["errors"][:20]:
            print("  " + e)
        report_fast(ans, t_ans, t_done, fo["time"])
    elif cmd == "terraindump":
        import numpy as np
        which = rest[0] if rest and rest[0] in ("final", "raw") else "final"
        rest = rest[1:] if rest and rest[0] in ("final", "raw") else rest
        t0 = time.time()
        arr = terraindump(which)
        if arr is None:
            sys.exit("the game's handlers do not know terraindump yet: run python scripts/build_mod.py --handlers")
        if rest and rest[0] == "check":
            # compare a random sample of cells with the slow terrainget route
            n = int(rest[1]) if len(rest) > 1 else 200
            rng = np.random.default_rng(1)
            ij = rng.integers(0, arr.shape[0], size=(n, 2))
            ans = ok(send([f"terrainget {which}"] + [f"{i} {j}" for i, j in ij], timeout=120))
            vals = ans[[k for k in ans if k != "ok"][0]]
            bad = sum(1 for (i, j), v in zip(ij, vals) if arr[j, i] * 64.0 != v)
            print(f"{n} cells compared with terrainget: {bad} differ")
            sys.exit(1 if bad else 0)
        out = rest[0] if rest else os.path.join(SHOTS, "terrain_dump.npy")
        os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
        np.save(out, arr)
        print(f"{which} heights {arr.shape[0]} x {arr.shape[1]}, {arr.min():.2f} to {arr.max():.2f} m, "
              f"saved to {out} in {time.time() - t0:.1f} s")
    elif cmd == "plant":
        # each file is one plant command, as written by make_trees.py; a folder means every .txt in
        # it; by default the held map's folder, and only batches made for the map the game holds
        files = batch_files("trees", rest, "make_trees.py")
        total = 0
        for i, f in enumerate(files, 1):
            with open(f, encoding="utf-8") as fh:
                lines = [l for l in fh.read().split("\n") if l]
            ans = ok(send(lines, timeout=300))
            total += ans["trees"]
            print(f"  {i}/{len(files)} {os.path.basename(f)}: {ans['trees']} trees, {len(ans['errors'])} errors, "
                  f"{ans['treeCount']} trees in the game", flush=True)
            for e in ans["errors"][:5]:
                print("    " + e)
            if any("limit" in e for e in ans["errors"]):
                sys.exit("the game's tree limit is reached")
        print(f"Planted {total} trees from {len(files)} files")
    elif cmd == "clear":
        fo, rest = fast_options(rest)
        forget_built("a clear by hand")
        head = fast_head("fastclear", box=fo["box"]) if fo["fast"] else "clear"
        ans, t_ans, t_done = timed([head + " " + " ".join(rest)], timeout=180, wait=fo["time"])
        print(f"Removed {ans['segments']} segments and {ans['nodes']} nodes")
        report_fast(ans, t_ans, t_done, fo["time"])
    elif cmd == "settle":
        t0 = time.perf_counter()
        ans = settle()
        if ans is None:
            sys.exit("the game's handlers do not know settle yet: run python scripts/build_mod.py --handlers")
        print(f"Settled at tick {ans['tick']} after {time.perf_counter() - t0:.1f} s: "
              f"{ans['nodes']} nodes, {ans['segments']} segments")
    elif cmd == "fps":
        ans = ok(send(["fps " + " ".join(rest)]))
        limit = "no limit" if ans["limit"] <= 0 else f"limit {ans['limit']}"
        print(f"Frame rate: {limit}, running at about {ans['now']} a second")
    elif cmd == "outside":
        outside(rest)
    elif cmd == "save":
        ans = ok(send([" ".join(["save"] + rest)], timeout=330))
        print(f"Saved {ans['name']} to {ans['path']} ({ans['bytes'] / 1e6:.1f} MB in {ans['seconds']} s)")
        if ans.get("backup"):
            print(f"  the old file was copied to {ans['backup']}")
    elif cmd == "paint":
        # each file is one resourceset or surfaceset command, as written by make_paint.py; the
        # names start with a number, so sorting sends them in the order make_paint.py intends; by
        # default the held map's folder, and only batches made for the map the game holds
        keep = "--keep" in rest
        rest = [r for r in rest if r != "--keep"]
        files = batch_files("paint", rest, "make_paint.py")
        if not files:
            sys.exit("no paint batches: run scripts/make_paint.py first")
        if not keep:
            a1 = ok(send(["resourceclear"], timeout=120))
            a2 = ok(send(["surfaceclear"], timeout=300))
            print(f"Cleared {a1['cleared']} in {a1['changed']} cells and every surface in {a2['changed']} cells")
        refused = 0
        for i, f in enumerate(files, 1):
            with open(f, encoding="utf-8") as fh:
                lines = [l for l in fh.read().split("\n") if l]
            ans = ok(send(lines, timeout=300))
            extra = ""
            if "pairCleared" in ans:
                refused += ans["refused"]
                extra = f", {ans['pairCleared']} had their pair cleared, {ans['refused']} refused"
            print(f"  {i}/{len(files)} {os.path.basename(f)}: {ans['changed']} of {ans['cells']} cells changed{extra}",
                  flush=True)
        if refused:
            print(f"{refused} fertile cells were refused because the game has forest there (from trees)")
        print(f"Sent {len(files)} files")
    elif cmd == "paintclear":
        what = rest[0] if rest else "all"
        if what not in ("resources", "surface", "forest", "all"):
            sys.exit(__doc__)
        if what in ("resources", "all"):
            ans = ok(send(["resourceclear"], timeout=120))
            print(f"Cleared {ans['cleared']} in {ans['changed']} cells")
        if what in ("surface", "all"):
            ans = ok(send(["surfaceclear"], timeout=300))
            print(f"Cleared every surface in {ans['changed']} cells")
        if what in ("forest", "all"):
            ans = ok(send(["forestfromtrees"], timeout=300))
            print(f"Forest worked out again from the trees: {ans['changed']} cells changed, "
                  f"{ans['forestCells']} cells have forest")
    elif cmd == "paintstat":
        for c in ("resourceget", "surfaceget"):
            ans = ok(send([c]))
            for k, v in ans.items():
                if k != "ok":
                    print(f"  {k:10s} {v['cells']:7d} cells, sum {v['sum']}")
    elif cmd == "paintsaved":
        ans = ok(send(["paintsaved"], timeout=60))
        if not ans["bridgeHasPaintSave"]:
            print(ans["note"])
        else:
            for what in ("lastSave", "lastLoad"):
                print(f"{what}: {json.dumps(ans['bridge'][what])}")
        now = ", ".join(f"{k} {v}" for k, v in ans["paintedNow"].items() if v)
        held = ans["entryBytes"] if ans["entryBytes"] is not None else "no"
        print(f"Painted now: {now or 'nothing'}; a save would write {ans.get('wouldSaveBytes', '?')} bytes; "
              f"the map in memory holds {held} saved bytes")
        print(f"Surface layer for bought tiles: {'on' if ans.get('layer') else 'off'} "
              f"({ans.get('layerCopies')} registered, {ans.get('detailedPatches')} bought tiles)")
    elif cmd in ("surfacelayer", "surfaceredraw"):
        ans = ok(send([" ".join([cmd] + rest[:1])], timeout=300))
        print(f"Surface layer for bought tiles: {'on' if ans.get('layer') else 'off'} "
              f"({ans.get('layerCopies')} registered, {ans.get('detailedPatches')} bought tiles), "
              f"{ans.get('blocksRedrawn')} blocks redrawn")
    elif cmd == "stationinfo":
        ans = ok(send(["stationinfo " + " ".join(rest)]))
        for p in ans["stations"]:
            print(f"{p['name']:40s} {p['ai'] or '':20s} {p['width']}x{p['length']} cells, track {p['trackLength']} m, "
                  f"{len(p['openEnds'])} open ends, {len(p['bufferEnds'])} buffer ends, {', '.join(p['trackNets'])}")
        if not rest:
            path = os.path.join(ROOT, "cache", "station_prefabs.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(ans["stations"], fh, indent=1)
            print(f"{len(ans['stations'])} stations written to {path}")
    elif cmd == "station":
        if len(rest) < 5:
            sys.exit(__doc__)
        ans = ok(send([" ".join(["station"] + rest[1:]), rest[0]], timeout=60))
        print(json.dumps(ans, indent=1))
    elif cmd == "buildingsnear":
        ans = ok(send(["buildingsnear " + " ".join(rest[:3])]))
        for b in ans["buildings"]:
            print(f"  building {b['id']} {b['name']} at ({b['x']:.0f}, {b['z']:.0f})")
    elif cmd == "stationremove":
        ans = ok(send(["stationremove " + rest[0]]))
        print(f"Removed building {ans['removed']} ({ans['name']}) and {ans['subBuildings']} sub-buildings")
    elif cmd == "validate":
        validate(rest)
    elif cmd == "serviceinfo":
        ans = ok(send(["serviceinfo " + " ".join(rest)], timeout=60))
        for p in ans["buildings"]:
            print(f"{p['name'][:40]:40s} {p['ai'] or '':20s} {p['service']}/{p['level']} {p['width']}x{p['length']} cells"
                  + (" custom" if p["custom"] else "") + (" sub-building" if p["subBuilding"] else ""))
        if not rest:
            path = os.path.join(ROOT, "cache", "service_prefabs.json")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(ans["buildings"], fh, indent=1)
            print(f"{len(ans['buildings'])} buildings written to {path}")
    elif cmd == "service":
        if len(rest) < 4:
            sys.exit(__doc__)
        ans = ok(send([" ".join(["service"] + rest[1:]), rest[0]], timeout=60))
        print(json.dumps(ans, indent=1))
    elif cmd == "harbourinfo":
        ans = ok(send(["harbourinfo " + " ".join(rest)]))
        for p in ans["buildings"]:
            print(f"{p['name']:40s} {p['ai'] or '':22s} {p['width']}x{p['length']} cells, {p['placementMode']}, "
                  f"{p['transport']}, {len(p['dockEnds'])} dock ends" + (", runway" if p.get("runway") else ""))
            for sb in p.get("subBuildings") or []:
                if isinstance(sb, dict):
                    print(f"    sub-building {sb['name']} at x {sb['position'][0]:.1f} z {sb['position'][2]:.1f}, angle {sb['angle']}")
        for n in ans["nets"]:
            print(f"  net {n['name']:30s} {n['ai'] or '':20s} half width {n['halfWidth']}, {n['transport']}, outside {n['outsideConnection']}")
        if not rest:
            path = os.path.join(ROOT, "cache", "harbour_prefabs.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"buildings": ans["buildings"], "nets": ans["nets"]}, fh, indent=1)
            print(f"{len(ans['buildings'])} buildings and {len(ans['nets'])} path pieces written to {path}")
    elif cmd == "harbourlist":
        ans = ok(send(["harbourlist"]))
        for b in ans["buildings"]:
            ends = ", ".join(f"{e['net']} {'linked' if e['linked'] else 'NOT linked'}{' (by its ferry path)' if e.get('by') == 'segment' else ''}" for e in b["ends"]) or "no dock or runway ends"
            print(f"  building {b['id']} {b['name']} at ({b['pos'][0]:.0f}, {b['pos'][2]:.0f}): {ends}")
        for k, v in ans["paths"].items():
            print(f"  {k}: {v['segments']} pieces, {v['outside']} outside connections")
    elif cmd == "median":
        median(rest)
    elif cmd == "medians":
        medians(rest)
    elif cmd == "nodectl":
        nodectl(rest)
    elif cmd == "newgame":
        names = [a for i, a in enumerate(rest) if not a.startswith("--") and (i == 0 or rest[i - 1] != "--timeout")]
        if len(names) < 2:
            sys.exit('usage: game.py newgame "MAP NAME" "CITY NAME" [right|map] [nomoney] [nounlock] [--timeout N] [--no-wait]')
        start_city([" ".join(["newgame"] + names[2:]), names[0], names[1]], rest)
    elif cmd == "loadgame":
        names = [a for i, a in enumerate(rest) if not a.startswith("--") and (i == 0 or rest[i - 1] != "--timeout")]
        if not names:
            sys.exit('usage: game.py loadgame "SAVE NAME" [--timeout N] [--no-wait]')
        start_city(["loadgame", " ".join(names)], rest)
    elif cmd == "editmap":
        names = [a for i, a in enumerate(rest) if not a.startswith("--") and a != "force" and (i == 0 or rest[i - 1] != "--timeout")]
        if not names:
            sys.exit('usage: game.py editmap "MAP NAME" [force] [--timeout N] [--no-wait]')
        edit_map(" ".join(names), rest)
    elif cmd in ("plugins", "pluginenable", "electricroads", "pausepanels", "stationremove"):
        # passed straight through: plugins [text]; pluginenable ID 0|1 (takes effect at the next
        # start; 81 Tiles 2 is 2862121823); electricroads [0|1]; pausepanels [reject]; stationremove ID
        print(json.dumps(ok(send([" ".join([cmd] + rest)], timeout=120)), indent=1))
    elif cmd == "unlockall":
        ans = ok(send(["unlockall"], timeout=300))
        how = "81 Tiles 2" if ans["eightyOneTiles"] else "the game's own 5 by 5 grid"
        print(f"{ans['tiles']} of {ans['of']} tiles owned ({how}); {ans['before']} before, "
              f"{ans['unlockedByGame']} bought through the game, {ans['forced']} forced, {ans['left']} left")
        for row in ans["rows"]:
            print("  " + row)
    elif cmd == "money":
        ans = ok(send([" ".join(["money"] + rest)]))
        shown = "unlimited (the Unlimited Money mod is on)" if ans["unlimited"] else f"{ans['shown']:,}"
        print(f"Cash {'set to' if ans['set'] else 'is'} {ans['cash']:,} (was {ans['before']:,}); the game shows {shown}")
    elif cmd == "transportline":
        transportline(rest)
    elif cmd == "transportlines":
        ans = ok(send([" ".join(["transportlines"] + rest)]))
        for ln in ans["lines"]:
            print(f"  line {ln['id']} {ln['type']} {ln['number']} \"{ln['name']}\" #{ln['color']}: {ln['stops']} stops"
                  + ("" if ln["complete"] else ", NOT closed")
                  + ((f", {ln['pathsFailed']} without a path on" if ln["pathsFailed"] else "")
                     + (f", {ln['pathsWaiting']} having their path found again" if ln["pathsWaiting"] else "")
                     if "pathsFailed" in ln else
                     # the mod before 7 December counted both as one
                     (f", {ln['pathsNotOk']} without a path on or having it found again" if ln["pathsNotOk"] else ""))
                  + f", {ln['vehicles']} vehicles (the game aims for {ln['targetVehicles']}), {ln['length']:.0f} m")
            for st in ln.get("stopList") or []:
                print(f"      {st['index']:3d} node {st['node']} at ({st['pos'][0]:.0f}, {st['pos'][2]:.0f}) on "
                      f"{st.get('lanePiece') or 'no lane'}, path on {st['pathOn']}"
                      + (f" {st['pathLength']:.0f} m" if st["pathOn"] == "ok" else ""))
        if not ans["lines"]:
            print("  no lines")
        for kind, depots in ans["depots"].items():
            working = [d for d in depots if d["active"] and d["productionRate"] > 0]
            print(f"  {kind} depots: {len(depots)}, {len(working)} working"
                  + "".join(f"\n      building {d['id']} {d['name']} at ({d['pos'][0]:.0f}, {d['pos'][2]:.0f}), "
                            f"{d['ownVehicles']} vehicles out"
                            # DepotAI.ProduceGoods offers vehicles while it has fewer out than this
                            + (f" of at most {(d['productionRate'] * d['maxVehicles'] + 99) // 100}"
                               if d.get("maxVehicles", 100000) < 16384 else "")
                            + f", production {d['productionRate']}"
                            + ("" if d["active"] else ", not active") for d in depots))
    elif cmd == "transportremove":
        if not rest:
            sys.exit("usage: game.py transportremove ID|all [TYPE]")
        ans = ok(send([" ".join(["transportremove"] + rest)]))
        print(f"Removed {ans['removed']} line(s) {ans['ids']}; {ans['left']} left"
              + (f" ({ans['keptBuildingLines']} that belong to buildings were kept)" if ans["keptBuildingLines"] else ""))
    elif cmd in ("detailpatch", "detailinfo"):
        # detailpatch all | x z [x z ...]: turn on a city's fine ground for those 1920 m patches
        ans = ok(send([" ".join([cmd] + rest)], timeout=600))
        print(json.dumps(ans, indent=1))
    else:
        sys.exit(__doc__)


def nodectl_apply(path):
    """Put the Node Controller settings make_networks.py wrote (lanesplit.py) on the built network.
    Only entries with a "type" are applied (the tapers, type Stretch); the lane-by-lane junctions
    look best left to the game. At each, the node within 3 m with as many segments as the entry
    has ends; each planned end matched to the segment of the same piece whose heading from the
    node is closest; then the type, every end at offset 0 with collision off, and each end's
    shift and stretch as planned."""
    plan = json.load(open(path))["junctions"]
    done = todo = 0
    for j in plan:
        if not j.get("type"):
            continue
        todo += 1
        x, z = j["at"]
        near = ok(send([f"nodectl near {x} {z} 3"], timeout=60))["nodes"]
        cand = [n for n in near if len(n["segments"]) == len(j["ends"])]
        if not cand:
            print(f"  ({x:.0f}, {z:.0f}): no node with {len(j['ends'])} pieces within 3 m")
            continue
        node = cand[0]["id"]
        ends = ok(send([f"nodectl sides {node}"], timeout=60))["ends"]
        used, args = set(), [f"T={j['type']}", "*.offset=0", "*.collision=0", "*.rotate=0"]
        for e in j["ends"]:
            best = max((g for g in ends if g["segment"] not in used and g["prefab"] == e["kind"]),
                       key=lambda g: g["dir"][0] * e["dir"][0] + g["dir"][1] * e["dir"][1], default=None)
            if best is None:
                print(f"  ({x:.0f}, {z:.0f}): no {e['kind']} at node {node}")
                break
            used.add(best["segment"])
            if e.get("shift"):
                args.append(f"{best['segment']}.shift={e['shift']}")
            if e.get("stretch"):
                args.append(f"{best['segment']}.stretch={e['stretch']}")
        else:
            ans = ok(send([" ".join(["nodectl", "set", str(node)] + args)], timeout=60))
            for note in ans["notes"]:
                print(f"  node {node}: {note}")
            print(f"  node {node} at ({x:.0f}, {z:.0f}): " + " ".join(args))
            done += 1
    print(f"Node Controller settings put on {done} of {todo} node(s)")


def nodectl(rest):
    """The nodectl command: the Node Controller Renewal mod through mod/Handlers_NodeCtl.cs."""
    if not rest:
        sys.exit(__doc__)
    sub = rest[0]
    if sub == "apply":
        return nodectl_apply(rest[1] if len(rest) > 1 else os.path.join(ROOT, "true scale", "Wellington nodectl.json"))
    ans = ok(send([" ".join(["nodectl"] + rest)], timeout=60))

    def show(n):
        dist = f" {n['dist']:.1f} m away" if "dist" in n else ""
        p = n["pos"]
        print(f"node {n['id']} at ({p[0]:.1f}, {p[1]:.1f}, {p[2]:.1f}){dist}, {n['flags']}"
              + (f", Node Controller {n['ncType']}" if n["nc"] else ""))
        for s in n["segments"]:
            print(f"    segment {s['id']:6d} {s['prefab']:32s} to node {s['other']}, "
                  f"heading ({s['dir'][0]:.2f}, {s['dir'][2]:.2f})")
        if n.get("xml") and sub == "get":
            print("    " + n["xml"].replace("\n", "\n    "))

    if sub in ("near", "get"):
        for n in ans["nodes"]:
            show(n)
    elif sub == "set":
        print("before: " + (ans["before"] or "").replace("\n", " "))
        print("after:  " + (ans["after"] or "").replace("\n", " "))
        for note in ans["notes"]:
            print("  note: " + note)
    elif sub == "sides":
        for e in ans["ends"]:
            print(f"segment {e['segment']:6d} {e['prefab']:24s} {'start' if e['start'] else 'end  '} "
                  f"left {e['left']:6.2f} right {e['right']:6.2f} heading ({e['dir'][0]:.2f}, {e['dir'][1]:.2f})")
    elif sub == "saved":
        print(f"{ans['bytes']} bytes")
        print(ans["xml"])
    else:
        print(json.dumps(ans, indent=1))


def median(rest):
    """The median command: the concrete barrier on the UK two-way motorway pieces. See
    mod/Handlers_Median.cs."""
    sub = rest[0] if rest else "status"
    ans = ok(send([" ".join(["median"] + (rest or ["status"]))], timeout=120))
    if sub == "dump":
        path = os.path.join(SHOTS, "median_dump.json")
        os.makedirs(SHOTS, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(ans["pieces"], fh, indent=1)
        for p in ans["pieces"]:
            mid = f", median {2 * p['medianHalf']:.2f} m between the inner lane edges" if "medianHalf" in p else ""
            props = sum(len(l["props"]) for l in p["lanes"])
            print(f"{p['name']}: {len(p['segments'])} segment and {len(p['nodes'])} node entries, "
                  f"{len(p['lanes'])} lanes with {props} props{mid}")
        print(f"Written to {path}")
        return
    if sub in ("on", "apply"):
        print(f"Marker in the map: {'yes' if ans['marker'] else 'no'}; settings: {ans['settings']}")
        for r in ans["report"]:
            if "skipped" in r:
                print(f"  {r['name']}: skipped ({r['skipped']})")
                continue
            cut = sum(s.get("trianglesCut", 0) for s in r["segments"] + r["nodes"])
            out = sum(1 for s in r["segments"] + r["nodes"] if s.get("leftOut"))
            fills = sum(1 for s in r["segments"] + r["nodes"] if s.get("fill") and not s["fill"].get("skipped"))
            print(f"  {r['name']}: median {r['medianEdgeToEdge']} m edge to edge, carriageway at y {r['carriagewayY']}, "
                  f"{len(r['propsLeftOut'])} props and {out} entries left out, {cut} triangles cut, {fills} meshes filled, "
                  f"barrier {'added' if r['barrier'] else 'not added'}" + (f" ({r['donorNote']})" if r.get("donorNote") else ""))
        if ans.get("note"):
            print(ans["note"])
        print(f"{ans['pieces']} pieces changed" + (". Save the map to keep the marker." if sub == "on" else ""))
    elif sub in ("off", "restore"):
        print(f"Marker in the map: {'yes' if ans['marker'] else 'no'}; {ans['restored']} pieces put back"
              + (", lanes moved back" if ans.get("lanesMovedBack") else ""))
    elif sub == "status":
        print(f"Marker in the map: {'yes, ' + ans['settings'] if ans['marker'] else 'no'}")
        print(f"Bridge applies it on load: {'yes' if ans['bridgeHasLoader'] else 'no (run build_mod.py and restart the game)'}")
        print(f"Last load: {json.dumps(ans['lastLoad'])}")
        for c in ans["changed"]:
            print(f"  changed now: {c['name']}")
        if not ans["changed"]:
            print("  no piece is changed now")
    else:
        print(json.dumps(ans, indent=1))


MEDIANS = os.path.join(ROOT, "true scale", "Wellington medians.json")


def medians(rest):
    """The medians command: the concrete median wall the mod draws along the paths medians.py
    works out for the default build. See mod/Handlers_Medians.cs."""
    sub = rest[0] if rest else "status"
    opts = [r for r in rest[1:] if "=" in r]
    args = [r for r in rest[1:] if "=" not in r]
    if sub == "set":
        path = args[0] if args else MEDIANS
        path = path if os.path.isabs(path) else os.path.join(ROOT, path)
        data = json.load(open(path, encoding="utf-8"))
        lines = []
        for p in data["paths"]:
            for s in p["pieces"]:
                nums = [v for pt in s["bez"] for v in pt] + [s["width"]] + list(s["cross"])
                lines.append(" ".join(f"{v:.3f}" for v in nums) + "|" + "|".join(s["sides"]))
        km = sum(p["length"] for p in data["paths"]) / 1000
        print(f"Sending {len(lines)} pieces ({km:.1f} km in {len(data['paths'])} paths) from {os.path.relpath(path, ROOT)}")
        ans = ok(send([" ".join(["medians", "set"] + opts)] + lines, timeout=120))
    else:
        ans = ok(send([" ".join(["medians", sub] + opts)], timeout=60))
    if sub in ("set", "draw"):
        if not ans.get("drawing"):
            print(f"Not drawing: {ans.get('note')}")
        else:
            print(f"Drawing {ans['pieces']} pieces with {ans['meshes']} meshes in layer {ans['layer']}, within "
                  f"{ans['maxDist']} m of the camera; carriageway surfaces {ans['surfaces']}"
                  + (f"; note: {ans['note']}" if ans.get("note") else ""))
        if sub == "set":
            print(f"Stored {ans['stored']} pieces ({ans['bytes']} bytes) in the map. Save the map to keep them.")
    elif sub in ("off", "stop"):
        print(("Paths taken out of the map; " if sub == "off" else "") + f"{ans['stopped']} drawer(s) stopped")
    elif sub == "status":
        st = ans["stored"]
        print("Paths in the map: " + (f"{st['pieces']} pieces, {st['km']} km" + (f" ({st['problem']})" if st.get("problem") else "")
                                      if st else "none"))
        print(f"Bridge draws them on load: {'yes' if ans['bridgeHasLoader'] else 'no (run build_mod.py and restart the game)'}")
        for d in ans["drawers"]:
            print(f"  drawing {d['pieces']} pieces: {d['drawnLastFrame']} draw calls last frame, at most {d['drawnMost']}, "
                  f"within {d['maxDist']} m, layer {d['layer']} ({d['assembly']})" + (f"; note: {d['note']}" if d.get("note") else ""))
        if not ans["drawers"]:
            print("  nothing is drawn now")
        print(f"Last load: {json.dumps(ans['lastLoad'])}")
    else:
        print(json.dumps(ans, indent=1))


def validate(rest):
    """The validate command: a report of what the game's road tool would refuse. It changes
    nothing in the game; see mod/Handlers_Validate.cs."""
    batch, out, box = 1024, os.path.join(SHOTS, "validate.json"), []
    i = 0
    while i < len(rest):
        if rest[i] == "--batch":
            batch = int(rest[i + 1]); i += 2
        elif rest[i] == "--out":
            out = rest[i + 1]; i += 2
        elif rest[i] == "box" and len(rest) >= i + 5:
            box = ["box"] + rest[i + 1:i + 5]; i += 5
        else:
            sys.exit("validate [box x0 z0 x1 z1] [--batch N] [--out file.json]")
    total = {"items": [], "tested": 0, "reported": 0, "pieceSkipped": 0, "failed": 0,
             "degenerate": 0, "noInfo": 0, "ms": 0, "batchMs": [], "box": box[1:] or None}
    first, size = 1, None
    started = time.time()
    while size is None or first < size:
        ans = ok(send([" ".join(["validate", str(first), str(first + batch - 1)] + box)], timeout=300))
        size = ans["size"]
        total["mode"] = ans["mode"]
        total["size"] = size
        total["items"] += ans["items"]
        for k in ("tested", "reported", "pieceSkipped", "failed", "degenerate", "noInfo", "ms"):
            total[k] += ans[k]
        total["batchMs"].append(ans["ms"])
        last = min(first + batch - 1, size - 1)
        print(f"  segments {first} to {last} of {size - 1}: tested {total['tested']}, "
              f"reported {total['reported']}, this batch {ans['ms']} ms", flush=True)
        first += batch
    total["seconds"] = round(time.time() - started, 1)
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(total, fh, indent=1)
    print(f"Tested {total['tested']} segments in {total['ms']} ms of game time "
          f"(slowest batch {max(total['batchMs'])} ms), {total['reported']} with something to say, "
          f"{total['failed']} where the game's test threw, {total['pieceSkipped']} tunnel or slope pieces "
          f"not asked which piece they should be (mode {total['mode']}).")
    print(f"Written to {out}. Sum it up with scripts/validate_report.py.")


def transportline(rest):
    """The transportline command: see Handlers_Transit.cs. Sends one line given as arguments, or
    one or more from a JSON file (make_lines.py's plan, or a single line)."""
    options = [a for a in rest if a == "dry" or a.startswith(("radius=", "wait=", "name=", "color=", "colour="))]
    words = [a for a in rest if a not in options]
    if not words:
        sys.exit("usage: game.py transportline FILE.json [N|NAME|bus|train|all] [dry] [radius=R] [wait=S]\n"
                 "       game.py transportline TYPE [name=NAME] [color=RRGGBB] [radius=R] [wait=S] [dry] x z [x z ...]")
    if words[0].lower().endswith(".json"):
        with open(words[0], encoding="utf-8") as fh:
            data = json.load(fh)
        lines = data["lines"] if "lines" in data else [data]
        pick = " ".join(words[1:])
        if "lines" in data and pick.lower() in {ln["type"] for ln in lines}:
            lines = [ln for ln in lines if ln["type"] == pick.lower()]      # every line of one type
        elif "lines" in data and pick != "all":
            if pick.isdigit() and int(pick) < len(lines):
                lines = [lines[int(pick)]]
            else:
                lines = [ln for ln in lines if pick and pick.lower() in ln["name"].lower()]
            if len(lines) != 1:
                print(f"{words[0]} (for the {data.get('map', '?')} map) has these lines; name one by number or name, "
                      "or a type (bus, train) for every line of it, or all:")
                for i, ln in enumerate(data["lines"]):
                    print(f"  {i}: {ln['type']:5s} {ln['name']}, {len(ln['stops'])} stops")
                sys.exit(1)
    else:
        coords = words[1:]
        if len(coords) < 4 or len(coords) % 2:
            sys.exit("transportline TYPE takes two stops or more, as x z pairs")
        lines = [{"type": words[0], "stops": [{"x": float(coords[i]), "z": float(coords[i + 1])} for i in range(0, len(coords), 2)]}]
    wait = next((float(o[5:]) for o in options if o.startswith("wait=")), 60.0)
    answers = []
    for ln in lines:
        head = ["transportline", ln["type"]]
        given = {o.split("=")[0] for o in options if "=" in o}
        if ln.get("color") and not given & {"color", "colour"}:
            head.append("color=" + ln["color"].lstrip("#"))
        if ln.get("radius") and "radius" not in given:
            head.append(f"radius={ln['radius']}")
        name = next((o[5:] for o in options if o.startswith("name=")), ln.get("name"))
        body = [f"name {name}"] if name else []
        for st in ln["stops"]:
            x, z = (st["x"], st["z"]) if isinstance(st, dict) else st[:2]
            label = st.get("label") if isinstance(st, dict) else None
            body.append(f"{x} {z}" + (f" {label}" if label else ""))
        ans = ok(send([" ".join(head + [o for o in options if not o.startswith("name=")])] + body, timeout=wait + 120))
        answers.append(ans)
        placed = [st for st in ans["stops"] if st["placed"]]
        what = "would stop" if ans["dry"] else "stops"
        print(f"{ans['type']} line " + (f"{ans['line']} \"{ans.get('name')}\"" if ans["line"] else "(none made)")
              + f": {what} at {len(placed)} of {len(ans['stops'])} points"
              + ("" if ans["dry"] or not ans["line"] else
                 (", closed" if ans["complete"] else ", NOT closed")
                 + f", {ans['pathsFailed']} without a path on, {ans['pathsWaiting']} still waiting for one"
                 + f", {ans['length']:.0f} m, the game aims for {ans['targetVehicles']} vehicles"
                 + f" (waited {ans['waited']:.0f} s" + ("" if ans["settled"] else ", paths not settled") + ")"))
        if ans.get("closeError"):
            print(f"  {ans['closeError']}")
        for st in ans["stops"]:
            label = st.get("label") or f"({st['asked'][0]:.0f}, {st['asked'][1]:.0f})"
            if not st["placed"]:
                print(f"  {st['index']:3d} {label}: NOT placed: {st['why']}")
                continue
            on = f"building {st['building']} {st['buildingName']}" if st["on"] == "building" else f"segment {st['segment']} {st['piece']}"
            path = "" if "pathOn" not in st else (f", path on {st['pathOn']}" + (f" {st['pathLength']:.0f} m" if st["pathOn"] == "ok" else ""))
            flag = "  <--" if st.get("pathOn") in ("failed", "none") or st["distance"] > 30 else ""
            print(f"  {st['index']:3d} {label}: " + (f"node {st['node']}, " if "node" in st else "")
                  + f"{st['distance']:.1f} m from the point, on {on}{path}{flag}")
        depots = ans["depots"]
        working = [d for d in depots if d["active"] and d["productionRate"] > 0]
        print(f"  depots that can send its vehicles: {len(depots)}, {len(working)} working"
              + ("" if working else ": the line gets no vehicles until there is one"))
    os.makedirs(SHOTS, exist_ok=True)
    out = os.path.join(SHOTS, "transportline.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(answers if len(answers) != 1 else answers[0], fh, indent=1, ensure_ascii=False)
    print(f"the game's answer is in {out}")


def outside(rest):
    """The outside command: see Handlers_Outside.cs for how the game makes outside connections."""
    mode = rest[0] if rest else "list"
    xyz = lambda p: f"({p[0]:.0f}, {p[2]:.0f}, height {p[1]:.1f})"
    if mode == "undo":
        if len(rest) < 2:
            sys.exit("say which segments to remove")
        ans = ok(send(["remove " + " ".join(rest[1:])]))
        print(f"Removed {ans['segments']} segments")
        return
    if mode == "list":
        ans = ok(send(["outside list"]))
        print(f"{len(ans['nodes'])} outside nodes")
        for n in ans["nodes"]:
            way = "/".join(w for w, k in (("in", "incoming"), ("out", "outgoing")) if n[k]) or "neither way"
            print(f"  node {n['id']} {n['segmentPrefab']} at {xyz(n['pos'])}: building {n['building']} "
                  f"{n['buildingPrefab']}, traffic {way}")
        print(f"{len(ans['buildings'])} buildings in the game's list of outside connections")
        for c in ans["counts"]:
            print(f"  {c['kind']}: {c['incoming']} incoming, {c['outgoing']} outgoing (the road tool allows {c['toolLimit']} each)")
        return
    if mode not in ("plan", "connect"):
        sys.exit(__doc__)
    ans = ok(send(["outside " + " ".join(rest)], timeout=120))
    for e in ans["ends"]:
        head = f"node {e['node']} {e.get('piece', '?')} at {xyz(e['from'])}"
        if "skip" in e:
            print(f"  {head}: skipped, {e['skip']}")
            continue
        print(f"  {head}: {e['run']:.0f} m out to {xyz(e['to'])}, last piece {e.get('lastPiece')}, "
              f"building {e['building']}")
        if e.get("spread", 0) > 0.5:
            print(f"    the outer end was moved {e['spread']:.0f} m along the edge to clear the other carriageway")
        if e["clamped"] > 0.5:
            print(f"    the outer end was moved {e['clamped']:.0f} m along the edge to keep it off the corner")
        if "crowded" in e:
            print(f"    warning: {e['crowded']}")
        if mode == "connect":
            way = "/".join(w for w, k in (("in", "incoming"), ("out", "outgoing")) if e.get(k)) or "neither way"
            if e.get("released"):
                print(f"    taken away again: no connection building")
            else:
                print(f"    new nodes {e.get('newNodes')}, new segments {e.get('newSegments')}, outer node {e.get('outer')}, "
                      f"connection building {e.get('connectionBuilding')}"
                      f"{' (made by the mod, as the game refused it for overlapping)' if e.get('forced') else ''}, traffic {way}")
            for k in ("error", "warning"):
                if k in e:
                    print(f"    {k}: {e[k]}")
    if mode == "connect":
        print(f"Connected {ans['connected']} of {len(ans['ends'])} ends")
        for c in ans["counts"]:
            print(f"  {c['kind']}: {c['incoming']} incoming, {c['outgoing']} outgoing (the road tool allows {c['toolLimit']} each)")


if __name__ == "__main__":
    main(sys.argv[1:])
