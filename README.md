# Wellington, New Zealand for Cities: Skylines (2015)

Wellington's land, roads and railways as a map for the original Cities: Skylines, along with the scripts that build it and the mod they use to talk to the game. The finished maps are on the Steam Workshop. Use this repository if you just want the road and rail data, or if you want to change the Wellington map or build something similar for somewhere else.

The Workshop maps are scaled to 1.5x horizontally (1 km on the ground is 1.5 km in the game), and elevation is left at its real height.

## What is here

| Folder | What it holds |
|---|---|
| `1.5x/` | The heightmap, the road and rail files for each version, and the plans for stations, harbours, trees and paint |
| `true scale/` | The parts of the real-size map that the 1.5x build also reads |
| `scripts/` | The Python that builds all of it |
| `mod/` | The Wellington Bridge mod, which lets the scripts send commands to the running game |
| `mod/SelectableMapBuildings/` | A small mod for players: it lets you select stations, harbours and airports that came with a map |

There are five versions of the network. Each is a pair of Move It files, such as `Wellington 1.5x primary roads.xml` and `Wellington 1.5x primary railways.xml`:

- **residential** has every street
- **tertiary**, **secondary** and **primary** stop at those road classes in OpenStreetMap
- **bare** has the railways and short road stubs at the map edge

`build_all.py` also makes a sixth, with no version in its name, which has the motorways and main roads.

## Making the map by hand

You need the Mass Transit DLC (every version but bare) and the Move It mod.

1. Copy `1.5x/Wellington 1.5x with roads.png` into `%LOCALAPPDATA%\Colossal Order\Cities_Skylines\Addons\MapEditor\Heightmaps`.
2. Copy the two XML files for the version you want into `%LOCALAPPDATA%\Colossal Order\Cities_Skylines\MoveItExports`.
3. Start a new map in the Map Editor with left-hand traffic, and import the heightmap.
4. Set the sea level to 40 m and let the simulation run. The sea fills in from the map edge.
5. In Move It, import each file and use Restore, which puts the pieces at their saved positions.
6. Drag the ends of the motorways to the map edge to make the outside connections. The lines stop 40 m short of it.

The scripts and the mod add the stations, harbours, airport, trees, terrain paint and street names on the Workshop maps, so a map made by hand won't have them.

## Rebuilding the files

You need Python 3 on Windows, Mac or Linux.

```
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python scripts/build_all.py --maps 1.5x
.venv\Scripts\python scripts/build_matrix.py --maps 1.5x
```

The first run downloads elevation tiles and OpenStreetMap data into `cache/`. OpenStreetMap changes every day, so your files will differ a little from the ones here. `scripts/selftest.py` checks the scripts without the game or a download.

To make a map of somewhere else, start with `scripts/maps.py`, which holds each map's centre and scale. Much of the rest was written for Wellington. The elevation source covers New Zealand only, and some places are named in the code.

## Building in the game

This part needs Windows and the game. Set `CS_GAME_DIR` to the folder that holds `Cities.exe` if it isn't the one in `scripts/build_mod.py`.

- `scripts/build_mod.py` compiles the Wellington Bridge mod with the C# compiler that comes with Windows and installs it.
- `scripts/game.py` sends one command at a time. Its opening notes list them all.
- `scripts/map_in_game.py` builds a version in the Map Editor with its trees, paint, names and sea, and saves it as a map.
- `scripts/map_ready.py` finishes a saved map for the Workshop.

These scripts were written for one PC, and the last two expect maps saved under specific names, so read the notes at the top of each script before running it. The bridge mod is only for building maps, so players don't need it. Note that `scripts/restart_game.py` closes the game without saving.

## Selectable Map Buildings

The game won't let you select buildings that were saved with a map. This mod clears the mark that stops you, for service buildings, when a city loads. It works with any map. To build it yourself, run `scripts/build_mod.py --selectable`.

## Licences

- **Code** (`scripts/` and `mod/`): MIT, in `LICENSE`.
- **Road, rail and other map data** (the XML and JSON files in `1.5x/` and `true scale/`, and the pictures drawn from them): Open Database Licence 1.0, https://opendatacommons.org/licenses/odbl/1-0/. Contains information from OpenStreetMap, © OpenStreetMap contributors, https://www.openstreetmap.org/copyright. The lines have been picked out, scaled, smoothed, simplified and moved apart to fit the game's pieces.
- **Elevation** (the heightmaps): made from the New Zealand LiDAR 1m DEM, sourced from Toitū Te Whenua Land Information New Zealand and licensed for reuse under CC BY 4.0, https://creativecommons.org/licenses/by/4.0/. It has been scaled, resampled to 16 m, raised by 42 m and shaped at the shore. The sea floor and gaps come from Terrain Tiles on AWS (Mapzen/Tilezen); New Zealand terrain data Copyright 2011 Crown copyright (c) Land Information New Zealand and the New Zealand Government (All rights reserved). The shoreline also uses OpenStreetMap.
- **Railway station platform positions** (used in `1.5x/Wellington 1.5x stations.json`): contains data from Metlink, Greater Wellington Regional Council, licensed for reuse under CC BY 4.0, https://creativecommons.org/licenses/by/4.0/. Moved to fit the map.

None of these organisations made or endorses this map. Cities: Skylines is made by Colossal Order and published by Paradox Interactive, and this project is not connected with either.
