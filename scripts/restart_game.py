"""Close Cities: Skylines (if it is running) and start it again without the Paradox launcher, then
wait until the bridge mod answers from the main menu.

    python scripts/restart_game.py [--no-close] [--wait SECONDS]

Started through Steam (steam://rungameid/255710), the game stops at the Paradox launcher until
someone clicks Play. Started directly, Cities.exe hands itself back to Steam, which opens the
launcher again, unless a steam_appid.txt holding the game's app id (255710) sits beside it: the
Steam library then takes the game as already running under Steam. This script writes that file
if it is missing and starts Cities.exe from its own folder. Steam itself must be running.

It closes the game with no warning, so save first: anything unsaved is lost. The bridge answers
ping in the main menu only after a full build_mod.py (its Host object, mod/Bridge.cs).
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import game

GAME_DIR = os.environ.get("CS_GAME_DIR", r"D:\SteamLibrary\steamapps\common\Cities_Skylines")
APP_ID = "255710"


def running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq Cities.exe", "/NH"], capture_output=True, text=True).stdout
    return "Cities.exe" in out


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-close", action="store_true", help="leave a running game alone and only wait for it")
    ap.add_argument("--wait", type=float, default=600.0, help="seconds to wait for the main menu")
    a = ap.parse_args(argv)
    if running() and not a.no_close:
        print("Closing Cities: Skylines", flush=True)
        subprocess.run(["taskkill", "/IM", "Cities.exe", "/F"], capture_output=True)
        for _ in range(30):
            if not running():
                break
            time.sleep(1)
    if not running():
        appid = os.path.join(GAME_DIR, "steam_appid.txt")
        if not os.path.exists(appid) or open(appid).read().strip() != APP_ID:
            with open(appid, "w") as fh:
                fh.write(APP_ID)
            print(f"  wrote {appid}", flush=True)
        print("Starting Cities.exe directly", flush=True)
        subprocess.Popen([os.path.join(GAME_DIR, "Cities.exe")], cwd=GAME_DIR,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    t0 = time.time()
    while time.time() - t0 < a.wait:
        time.sleep(10)
        if not running():
            sys.exit("Cities.exe is not running (it may have handed itself to Steam and the launcher)")
        try:
            ans = game.send(["ping"], timeout=15)
        except Exception:
            continue
        if ans.get("mode") == "MainMenu" and not ans.get("loading"):
            print(f"At the main menu after {time.time() - t0:.0f} s", flush=True)
            return
        print(f"  {time.time() - t0:4.0f} s: {json.dumps(ans)[:120]}", flush=True)
    sys.exit(f"no main menu after {a.wait:.0f} s")


if __name__ == "__main__":
    main(sys.argv[1:])
