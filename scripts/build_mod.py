"""Compile the Wellington Bridge mod and install it.

    python scripts/build_mod.py            compile both libraries and install them
    python scripts/build_mod.py --handlers compile and install only the command handlers
    python scripts/build_mod.py --check    compile both libraries into mod/build-check and
                                           install nothing, to check the code compiles
    python scripts/build_mod.py --selectable  compile and install only Selectable Map Buildings, the
                                           small standalone mod for players (add --check to only compile)

The bridge (mod/Bridge.cs and mod/Bridge_*.cs) goes in the game's Mods folder and needs a game restart when it
changes. The handlers (mod/Handlers.cs) go in WellingtonBridge\\handlers, where the running
game picks up each new copy within a second. Each copy gets its own assembly name, because
the game cannot load two libraries with the same name.

Uses the C# compiler that comes with Windows, compiling against the game's own libraries so
the result runs on the game's .NET 3.5 runtime.
"""
import glob
import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GAME = os.environ.get("CS_GAME_DIR", r"D:\SteamLibrary\steamapps\common\Cities_Skylines")
MANAGED = os.path.join(GAME, "Cities_Data", "Managed")
CSC = r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
LOCAL = os.path.join(os.environ["LOCALAPPDATA"], "Colossal Order", "Cities_Skylines")
MOD_DIR = os.path.join(LOCAL, "Addons", "Mods", "WellingtonBridge")
HANDLER_DIR = os.path.join(LOCAL, "WellingtonBridge", "handlers")
BUILD = os.path.join(ROOT, "mod", "build")
REFS = ["mscorlib", "System", "System.Core", "UnityEngine", "Assembly-CSharp", "ColossalManaged", "ICities"]


def compile_(src, out):
    src = src if isinstance(src, list) else [src]
    cmd = [CSC, "/nologo", "/noconfig", "/nostdlib+", "/target:library", "/langversion:3", "/optimize+",
           f"/out:{out}"] + [f"/reference:{os.path.join(MANAGED, r + '.dll')}" for r in REFS] + src
    r = subprocess.run(cmd, capture_output=True, text=True)
    text = (r.stdout + r.stderr).strip()
    if text:
        print(text)
    if r.returncode != 0:
        sys.exit(f"compiling {', '.join(os.path.basename(f) for f in src)} failed")


def bridge_sources():
    # Bridge.cs and any Bridge_<topic>.cs beside it (Bridge_PaintSave.cs keeps the painted surface
    # in saved maps); these are loaded when the game starts, so a change needs a restart
    return sorted(glob.glob(os.path.join(ROOT, "mod", "Bridge*.cs")))


def check():
    out_dir = os.path.join(ROOT, "mod", "build-check")
    os.makedirs(out_dir, exist_ok=True)
    print("Compiling the bridge")
    compile_(bridge_sources(), os.path.join(out_dir, "WellingtonBridge.dll"))
    print("Compiling the handlers")
    compile_(sorted(glob.glob(os.path.join(ROOT, "mod", "Handlers*.cs"))),
             os.path.join(out_dir, "WellingtonHandlers_check.dll"))
    print(f"  both compile; nothing installed (output in {out_dir})")


def selectable(install):
    """mod/SelectableMapBuildings: its own mod, with nothing of the bridge in it."""
    name = "SelectableMapBuildings"
    out = os.path.join(ROOT, "mod", "build" if install else "build-check", name + ".dll")
    os.makedirs(os.path.dirname(out), exist_ok=True)
    compile_(os.path.join(ROOT, "mod", name, name + ".cs"), out)
    print(f"  compiled {out}")
    if install:
        to = os.path.join(LOCAL, "Addons", "Mods", name)
        os.makedirs(to, exist_ok=True)
        shutil.copy2(out, to)
        print(f"  installed in {to}")


def main():
    if "--selectable" in sys.argv:
        selectable("--check" not in sys.argv)
        return
    if "--check" in sys.argv:
        check()
        return
    os.makedirs(BUILD, exist_ok=True)
    os.makedirs(HANDLER_DIR, exist_ok=True)
    if "--handlers" not in sys.argv:
        print("Compiling the bridge")
        out = os.path.join(BUILD, "WellingtonBridge.dll")
        compile_(bridge_sources(), out)
        os.makedirs(MOD_DIR, exist_ok=True)
        try:
            shutil.copy2(out, MOD_DIR)
            print(f"  installed in {MOD_DIR}")
        except PermissionError:
            print("  the game has the old copy open; quit the game and run this again to install it")
    print("Compiling the handlers")
    name = f"WellingtonHandlers_{time.strftime('%Y%m%d_%H%M%S')}.dll"
    out = os.path.join(BUILD, name)
    # Handlers.cs and any Handlers_<topic>.cs beside it, each adding commands to the same class
    compile_(sorted(glob.glob(os.path.join(ROOT, "mod", "Handlers*.cs"))), out)
    for old in glob.glob(os.path.join(BUILD, "WellingtonHandlers_*.dll")):
        if old != out:
            os.remove(old)
    shutil.copy2(out, HANDLER_DIR)
    for old in glob.glob(os.path.join(HANDLER_DIR, "WellingtonHandlers_*.dll")):
        if os.path.basename(old) != name:
            try:
                os.remove(old)
            except PermissionError:
                pass
    print(f"  installed {name}")


if __name__ == "__main__":
    main()
