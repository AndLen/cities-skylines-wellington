// newgame, loadgame, editmap, unlockall and money: turn a saved map into a running city, set it up for
// testing and go back to the map in the Map Editor (editmap has its own notes further down). See
// Handlers.cs for how commands arrive, and Bridge.cs for how they arrive in the main
// menu, where newgame, loadgame and editmap also work (once the bridge library with its host object is
// installed and the game restarted).
//
//   newgame [right|map] [nomoney] [nounlock]
//   <map name>
//   <city name>
//       Start a new city from a saved map, as the New Game panel does. The map is looked up among
//       the map assets the game knows (PackageManager.FilterAssets(UserAssetType.MapMetaData), the
//       list NewGamePanel.Refresh builds its own from), by the map's name, the asset's name or the
//       .crp file's name, preferring a file in the user's Maps folder. The city drives on the left
//       unless "right" is given; "map" leaves the map's own setting alone. Unless "nomoney" or
//       "nounlock" is given, the game's own Unlimited Money and Unlock All mods are switched on
//       for this city (see below). The answer is written as soon as the load has started; "ping"
//       then says "Loading" until the city is up and "Game" with the city's name after that.
//
//   loadgame
//   <save name>
//       Load a saved city, as the Load Game panel does. The save is looked up among the game's
//       save assets by the name in the game's list, the city's name or the .crp file's name.
//
//   unlockall
//       Buy every map tile for nothing: all 81 when 81 Tiles 2 is at work, 25 otherwise.
//
//   money [N]
//       Set the city's cash to N (whole units, as the game shows it). Without N it reports.
//
// What the game does, from its decompiled code:
//   - NewGamePanel.StartNewGameRoutine makes a SimulationMetaData with m_CityName, a new GUID in
//     m_gameInstanceIdentifier, m_invertTraffic from the panel's tick box, m_disableAchievements
//     False, m_startingDateTime and m_currentDateTime now, m_newGameAppVersion, m_updateMode
//     NewGameFromMap, m_MapName from the map's MapMetaData and the map's theme if it names one
//     (m_MapThemeMetaData), then calls LoadingManager.LoadLevel(mapMetaData.assetRef, "Game",
//     "InGame", metaData). It does not set m_environment: LoadSimulationData reads the map's own
//     SimulationMetaData from the file and merges these values over it (SimulationMetaData.Merge),
//     so the environment stays the map's. newgame does the same.
//   - LoadLevel's fifth argument, forceEnvironmentReload, matters when a level is already loaded.
//     Without it LoadLevelCoroutine keeps the loaded scenes when the environment and theme are
//     the same, which is right from one city to another but would leave the Map Editor's tools
//     and interface over a city. The editor's own "Test Map" (PauseMenu.TestMap) passes true for
//     that reason, and so does newgame whenever the loaded level is not a city.
//   - LoadLevel over a loaded level does not fire m_levelUnloaded, so the game keeps the loading
//     and threading extensions it has: mods are not asked again (no OnCreated) what mode they are
//     in. A mod that switched itself off for the Map Editor stays off in a city started from the
//     editor. 81 Tiles 2 is one: its Loading.OnCreated takes its patches away in any mode but
//     Game, and its Mod.OnEnabled disables the main menu's Map Editor buttons. So a city with 81
//     tiles has to be started from the main menu, in a game session started with that mod on.
//   - Unlimited money and all milestones at the start: SimulationMetaData.m_modOverride maps
//     "Builtin/UnlimitedMoney" and "Builtin/UnlockAll" (the keys LoadingManager.CheckMetaData
//     uses for scenarios) to true. LoadingManager.MetaDataLoaded turns each entry into that
//     plugin's overrideState, so the game's own two mods are on for this city whatever the
//     Content Manager says, and off again in the next level that doesn't ask. m_modOverride is
//     saved with the city (SimulationMetaData.Serialize), so a save of it keeps them.
//     MetaDataLoaded also sets m_disableAchievements to True itself when any mod is on.
//   - NewGamePanel only lists maps saved with "Publish" ticked (MapMetaData.isPublished) and asks
//     once whether to have random disasters. newgame does neither: any map the game knows will
//     load, and the disaster setting stays as it is.
//   - LoadPanel.LoadRoutine: SavePanel.lastLoadedName and lastCloudSetting, a SimulationMetaData
//     with m_CityName from the save's SaveGameMetaData and m_updateMode LoadGame,
//     m_disableAchievements True for a Workshop save, the theme, then LoadLevel(assetRef, "Game",
//     "InGame", metaData).
//   - GameAreaManager.UnlockArea(index) is what GameAreaTool calls on the simulation thread once
//     the tile is paid for; calling it alone costs nothing. It refuses (CanUnlock) a tile with no
//     owned neighbour, a tile past MaxAreaCount (9 unless raised; IAreas.maxAreaCount allows 25)
//     and a tile whose area milestone hasn't passed. It then takes the next terrain detail patch
//     for the tile (TerrainManager.SetDetailedPatch) and gives the tile back if there is none.
//   - 81 Tiles 2 (EightyOne2.dll) does not just raise m_maxAreaCount: it makes m_areaGrid 81 long
//     (9 x 9, index z * 9 + x), prefixes MaxAreaCount to answer 81, and rewrites UnlockArea,
//     CanUnlock and the rest for the 9 x 9 grid. Its own "unlock all" button sets its internal
//     GameAreaManagerPatches.ForceUnlocking, which makes CanUnlock skip the milestone, and calls
//     UnlockArea(z * 9 + x) on the simulation thread until nothing is left. unlockall does the
//     same through reflection when the grid is 81 long.
//   - EconomyManager.m_cashAmount (private, in hundredths) is the cash; m_lastCashAmount is what
//     the interface shows, refreshed from it through the economy extensions, where Unlimited
//     Money answers long.MaxValue.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework;
using ColossalFramework.IO;
using ColossalFramework.Math;
using ColossalFramework.Packaging;
using ColossalFramework.PlatformServices;
using ColossalFramework.Plugins;
using ColossalFramework.UI;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const string UnlimitedMoneyKey = "Builtin/UnlimitedMoney";
        const string UnlockAllKey = "Builtin/UnlockAll";

        // ---- newgame ----

        public static void Cmd_newgame(string[] args, string[] lines, string outPath)
        {
            try
            {
                string mapName = lines.Length > 1 ? lines[1].Trim() : "";
                string cityName = lines.Length > 2 ? lines[2].Trim() : "";
                if (mapName.Length == 0 || cityName.Length == 0)
                { Answer(outPath, Fail("newgame takes the map's name on the second line and the city's name on the third")); return; }
                SimulationMetaData.MetaBool invert = SimulationMetaData.MetaBool.True;
                bool money = true, unlock = true;
                foreach (string a in args)
                {
                    if (a == "left") invert = SimulationMetaData.MetaBool.True;
                    else if (a == "right") invert = SimulationMetaData.MetaBool.False;
                    else if (a == "map") invert = SimulationMetaData.MetaBool.Undefined;
                    else if (a == "nomoney") money = false;
                    else if (a == "nounlock") unlock = false;
                    else { Answer(outPath, Fail("unknown option: " + a + " (left, right, map, nomoney, nounlock)")); return; }
                }
                string busy = CannotLoad();
                if (busy != null) { Answer(outPath, Fail(busy)); return; }

                Package.Asset listed;
                string problem;
                MapMetaData map = FindListed<MapMetaData>(UserAssetType.MapMetaData, mapName, DataLocation.mapLocation, "map", out listed, out problem);
                if (map == null) { Answer(outPath, Fail(problem)); return; }

                // as NewGamePanel.StartNewGameRoutine
                SimulationMetaData ngs = new SimulationMetaData();
                ngs.m_CityName = cityName;
                ngs.m_gameInstanceIdentifier = Guid.NewGuid().ToString();
                ngs.m_invertTraffic = invert;
                ngs.m_disableAchievements = SimulationMetaData.MetaBool.False;
                ngs.m_startingDateTime = DateTime.Now;
                ngs.m_currentDateTime = DateTime.Now;
                ngs.m_newGameAppVersion = BuildConfig.APPLICATION_VERSION;
                ngs.m_updateMode = SimulationManager.UpdateMode.NewGameFromMap;
                ngs.m_MapName = map.mapName;
                string theme = ApplyTheme(ngs, map.mapThemeRef);

                // the game's own Unlimited Money and Unlock All, switched on for this city
                string moneyMod = null, unlockMod = null;
                if (money || unlock)
                {
                    ngs.m_modOverride = new Dictionary<string, bool>();
                    if (money) moneyMod = OverrideOn(ngs, UnlimitedMoneyKey);
                    if (unlock) unlockMod = OverrideOn(ngs, UnlockAllKey);
                    if (ngs.m_modOverride.Count == 0) ngs.m_modOverride = null;
                }

                string from = Ping_Mode();
                bool force = from != "MainMenu" && from != "Game";   // as PauseMenu.TestMap from the editor
                Coroutine load = Singleton<LoadingManager>.instance.LoadLevel(map.assetRef, "Game", "InGame", ngs, force);
                if (load == null) { Answer(outPath, Fail("the game refused to start the load (it is loading or quitting)")); return; }
                Debug.Log("[WellingtonBridge] newgame: loading map " + map.mapName + " as city " + cityName + " from " + from);
                Answer(outPath, "{\"ok\":true,\"started\":true,\"city\":" + Q(cityName)
                    + ",\"map\":" + Q(map.mapName)
                    + ",\"file\":" + Q(listed.package != null ? listed.package.packagePath : null)
                    + ",\"published\":" + (IsPublished(map) ? "true" : "false")
                    + ",\"gameId\":" + Q(ngs.m_gameInstanceIdentifier)
                    + ",\"invertTraffic\":" + Q(invert.ToString())
                    + ",\"theme\":" + Q(theme)
                    + ",\"unlimitedMoney\":" + Q(money ? moneyMod : "not asked for")
                    + ",\"unlockAll\":" + Q(unlock ? unlockMod : "not asked for")
                    + ",\"from\":" + Q(from)
                    + ",\"forcedReload\":" + (force ? "true" : "false")
                    + ",\"eightyOneTiles\":" + Q(EightyOneState()) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // ---- editmap ----
        //
        //   editmap [force]
        //   <map name>
        //       Open a saved map in the Map Editor, as the editor's Load Map panel does. The way
        //       back from a city started with newgame. The map is looked up as newgame does.
        //
        // From the decompiled game:
        //   - LoadMapPanel.LoadRoutine sets SaveMapPanel.lastLoadedName (the asset's name),
        //     lastLoadedAsset (the map's name) and lastPublished, so the editor's Save dialog and
        //     our save command start from this map's name. It makes a SimulationMetaData with
        //     m_WorkshopPublishedFileId (the package name if it is a number, else invalid),
        //     m_updateMode LoadMap, the map's theme, and m_mapEditorMapPackage = package name +
        //     "." + asset name (the asset's fullName, which PauseMenu.GetMapMetaData looks up for
        //     "Test Map"), then calls LoadLevel(mapMetaData.assetRef, "MapEditor", "InMapEditor",
        //     metaData). It leaves m_environment alone unless a theme forces one, so the map's
        //     own is used.
        //   - The panel runs in the main menu or the editor. From a city the scenes have to be
        //     loaded again, so forceEnvironmentReload is true whenever the loaded level is not
        //     the Map Editor, as in PauseMenu.ReturnToMapEditor.
        //   - What comes back with the map: the heights, the network, trees, water sources, the
        //     water itself and the sea level (WaterSimulation.Data writes m_currentSeaLevel and
        //     sets m_nextSeaLevel from it on load), and every mod's serialised data
        //     (SimulationManager.m_serializableDataStorage), so the bridge paints the saved
        //     surface back (Bridge_PaintSave.cs, OnLoadData) and draws the stored median paths
        //     (Bridge_Median.cs, OnLevelLoaded). What does not: the fine ground that detailpatch
        //     turns on, because TerrainManager.Data.AfterDeserialize sets m_detailPatchCount and
        //     every patch's m_simDetailIndex to 0 on every load and only a city's bought tiles
        //     get it again. Nothing done in the city comes back either: the file loaded is the
        //     map's, not the city's.
        //   - 81 Tiles 2 keeps its patches when a level loads over a city (no OnCreated runs),
        //     so the editor would run, and save maps, with that mod's 9 x 9 tile grid and its
        //     own save format. editmap refuses then unless "force" is given. From the main menu
        //     the mod takes its patches away by itself when it sees the editor.

        public static void Cmd_editmap(string[] args, string[] lines, string outPath)
        {
            try
            {
                string mapName = lines.Length > 1 ? lines[1].Trim() : "";
                if (mapName.Length == 0) { Answer(outPath, Fail("editmap takes the map's name on the second line")); return; }
                bool forced = false;
                foreach (string a in args)
                {
                    if (a == "force") forced = true;
                    else { Answer(outPath, Fail("unknown option: " + a + " (force)")); return; }
                }
                string busy = CannotLoad();
                if (busy != null) { Answer(outPath, Fail(busy)); return; }
                string from = Ping_Mode();
                bool patched81 = from != "MainMenu" && EightyOnePatches() != null && GameAreaManager.instance.m_areaGrid.Length == 81;
                if (patched81 && !forced)
                {
                    Answer(outPath, Fail("81 Tiles 2 is at work in this " + from + " level and would stay at work in the Map Editor, "
                        + "where a saved map would get its 81-tile data. Restart the game with that mod off, or say \"editmap force\""));
                    return;
                }

                Package.Asset listed;
                string problem;
                MapMetaData map = FindListed<MapMetaData>(UserAssetType.MapMetaData, mapName, DataLocation.mapLocation, "map", out listed, out problem);
                if (map == null) { Answer(outPath, Fail(problem)); return; }

                // as LoadMapPanel.LoadRoutine
                SaveMapPanel.lastLoadedName = listed.name;
                SaveMapPanel.lastLoadedAsset = map.mapName;
                SaveMapPanel.lastPublished = IsPublished(map);
                string packageName = listed.package != null ? listed.package.packageName : "";
                PublishedFileId workshopId = PublishedFileId.invalid;
                ulong id;
                if (ulong.TryParse(packageName, out id)) workshopId = new PublishedFileId(id);
                SimulationMetaData ngs = new SimulationMetaData();
                ngs.m_WorkshopPublishedFileId = workshopId;
                ngs.m_updateMode = SimulationManager.UpdateMode.LoadMap;
                string theme = ApplyTheme(ngs, map.mapThemeRef);
                ngs.m_mapEditorMapPackage = packageName + "." + listed.name;

                bool force = from != "MainMenu" && from != "MapEditor";   // as PauseMenu.ReturnToMapEditor from a city
                Coroutine load = Singleton<LoadingManager>.instance.LoadLevel(map.assetRef, "MapEditor", "InMapEditor", ngs, force);
                if (load == null) { Answer(outPath, Fail("the game refused to start the load (it is loading or quitting)")); return; }
                Debug.Log("[WellingtonBridge] editmap: loading map " + map.mapName + " into the Map Editor from " + from);
                Answer(outPath, "{\"ok\":true,\"started\":true,\"map\":" + Q(map.mapName)
                    + ",\"asset\":" + Q(listed.name)
                    + ",\"mapPackage\":" + Q(ngs.m_mapEditorMapPackage)
                    + ",\"file\":" + Q(listed.package != null ? listed.package.packagePath : null)
                    + ",\"published\":" + (IsPublished(map) ? "true" : "false")
                    + ",\"theme\":" + Q(theme)
                    + ",\"from\":" + Q(from)
                    + ",\"forcedReload\":" + (force ? "true" : "false")
                    + ",\"eightyOneTiles\":" + Q(patched81 ? "at work (forced)" : EightyOneState()) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // ---- loadgame ----

        public static void Cmd_loadgame(string[] args, string[] lines, string outPath)
        {
            try
            {
                string saveName = lines.Length > 1 ? lines[1].Trim() : string.Join(" ", args).Trim();
                if (saveName.Length == 0) { Answer(outPath, Fail("loadgame takes the save's name on the second line")); return; }
                string busy = CannotLoad();
                if (busy != null) { Answer(outPath, Fail(busy)); return; }

                Package.Asset listed;
                string problem;
                SaveGameMetaData save = FindListed<SaveGameMetaData>(UserAssetType.SaveGameMetaData, saveName, DataLocation.saveLocation, "save", out listed, out problem);
                if (save == null) { Answer(outPath, Fail(problem)); return; }

                // as LoadPanel.LoadRoutine
                Package.Asset data = save.assetRef;
                SavePanel.lastLoadedName = listed.name;
                SavePanel.lastCloudSetting = data.package != null && PackageManager.IsCloudPath(data.package.packagePath);
                SimulationMetaData ngs = new SimulationMetaData();
                ngs.m_CityName = save.cityName;
                ngs.m_updateMode = SimulationManager.UpdateMode.LoadGame;
                if (data.package != null && data.package.GetPublishedFileID() != PublishedFileId.invalid)
                    ngs.m_disableAchievements = SimulationMetaData.MetaBool.True;
                string theme = ApplyTheme(ngs, save.mapThemeRef);

                string from = Ping_Mode();
                bool force = from != "MainMenu" && from != "Game";
                Coroutine load = Singleton<LoadingManager>.instance.LoadLevel(data, "Game", "InGame", ngs, force);
                if (load == null) { Answer(outPath, Fail("the game refused to start the load (it is loading or quitting)")); return; }
                Debug.Log("[WellingtonBridge] loadgame: loading save " + listed.name + " (city " + save.cityName + ") from " + from);
                Answer(outPath, "{\"ok\":true,\"started\":true,\"save\":" + Q(listed.name)
                    + ",\"city\":" + Q(save.cityName)
                    + ",\"file\":" + Q(listed.package != null ? listed.package.packagePath : null)
                    + ",\"theme\":" + Q(theme)
                    + ",\"from\":" + Q(from)
                    + ",\"forcedReload\":" + (force ? "true" : "false")
                    + ",\"eightyOneTiles\":" + Q(EightyOneState()) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // "MainMenu", "Loading", or the loaded level's mode ("Game", "MapEditor", ...)
        static string Ping_Mode()
        {
            string noLevel = NoLevel();
            if (noLevel == null) return ToolManager.instance.m_properties.m_mode.ToString();
            return noLevel == "the game is loading" ? "Loading" : "MainMenu";
        }

        // Why a level can't be loaded now, or null if it can.
        static string CannotLoad()
        {
            if (!Singleton<LoadingManager>.exists) return "the game has not started";
            if (Singleton<LoadingManager>.instance.m_currentlyLoading) return "the game is already loading";
            if (SavePanel.isSaving || SaveMapPanel.isSaving) return "a save is running; wait for it to finish";
            if (jobs.Count > 0) return jobs.Count + " mod job(s) still running; wait for them to answer first";
            return null;
        }

        static bool IsPublished(MapMetaData map)
        {
            return map.mapName != null && map.isPublished;
        }

        // The map theme a map or save names, as NewGamePanel and LoadPanel set it. Returns its name.
        static string ApplyTheme(SimulationMetaData ngs, string themeRef)
        {
            if (themeRef == null) return null;
            Package.Asset asset = PackageManager.FindAssetByName(themeRef, UserAssetType.MapThemeMetaData);
            if (asset == null) return themeRef + " (not found; the map's environment is used)";
            ngs.m_MapThemeMetaData = asset.Instantiate<MapThemeMetaData>();
            ngs.m_MapThemeMetaData.SetSelfRef(asset);
            return themeRef;
        }

        // Adds a mod override for one of the game's own mods if the game has it. Says what happened.
        static string OverrideOn(SimulationMetaData ngs, string key)
        {
            foreach (PluginManager.PluginInfo p in Singleton<PluginManager>.instance.GetPluginsInfo())
            {
                if (((p.isBuiltin ? "Builtin" : "User") + "/" + p.name) != key) continue;
                ngs.m_modOverride[key] = true;
                return "on for this city through m_modOverride " + key + (p.isEnabledNoOverride ? " (the mod is also on in the Content Manager)" : "");
            }
            return "the game has no mod " + key + "; not set";
        }

        // Finds a map or a save among the game's assets by name. Returns its metadata, with the
        // listed asset in "listed", or null with the reason in "problem".
        static T FindListed<T>(Package.AssetType type, string want, string userDir, string what, out Package.Asset listed, out string problem) where T : MetaData
        {
            listed = null;
            problem = null;
            // A map or save written in this session is indexed as the transient package the save
            // built, whose data asset points at a temp file the save then deleted, so LoadLevel fails
            // with "Failed to get stream!". Read the file on disk into the index again first.
            try
            {
                string onDisk = Path.Combine(userDir, PathEscaper.Escape(want) + PackageManager.packageExtension);
                if (File.Exists(onDisk)) PackageManager.Update(onDisk);
            }
            catch (Exception e) { Debug.Log("[WellingtonBridge] package refresh failed: " + e.Message); }
            List<Package.Asset> hits = new List<Package.Asset>();
            List<T> hitMeta = new List<T>();
            List<bool> hitUser = new List<bool>();
            List<string> known = new List<string>();
            string userFull = Path.GetFullPath(userDir).TrimEnd('\\', '/');
            foreach (Package.Asset item in PackageManager.FilterAssets(type))
            {
                if (item == null || !item.isEnabled) continue;
                T meta;
                try { meta = item.Instantiate<T>(); }
                catch (Exception) { continue; }
                if (meta == null || meta.assetRef == null) continue;
                string path = item.package != null ? item.package.packagePath : null;
                string file = path != null ? Path.GetFileNameWithoutExtension(path) : null;
                bool user = path != null && string.Equals(Path.GetDirectoryName(Path.GetFullPath(path)).TrimEnd('\\', '/'), userFull, StringComparison.OrdinalIgnoreCase);
                MapMetaData asMap = meta as MapMetaData;
                SaveGameMetaData asSave = meta as SaveGameMetaData;
                string title = asMap != null ? asMap.mapName : asSave != null ? asSave.cityName : null;
                if (user) known.Add(asMap != null ? title : item.name);
                if (!SameName(want, title) && !SameName(want, item.name) && !SameName(want, file)
                    && !SameName(PathEscaper.Escape(want), file)) continue;
                hits.Add(item); hitMeta.Add(meta); hitUser.Add(user);
            }
            // a file in the user's own folder wins over the game's and the Workshop's
            int userHits = 0, pick = -1;
            for (int i = 0; i < hits.Count; i++) if (hitUser[i]) { userHits++; pick = i; }
            if (userHits == 0 && hits.Count == 1) pick = 0;
            if (userHits > 1 || (userHits == 0 && hits.Count > 1))
            {
                StringBuilder b = new StringBuilder("more than one " + what + " is called " + want + ": ");
                for (int i = 0; i < hits.Count; i++)
                    b.Append(i > 0 ? "; " : "").Append(hits[i].package != null ? hits[i].package.packagePath : hits[i].name);
                b.Append(". Give the .crp file's name instead");
                problem = b.ToString();
                return null;
            }
            if (pick < 0)
            {
                known.Sort(StringComparer.OrdinalIgnoreCase);
                problem = "the game knows no " + what + " called " + want + ". In " + userDir + " it has: " + string.Join(", ", known.ToArray())
                    + ". A file saved a moment ago may take the game a few seconds to notice";
                return null;
            }
            listed = hits[pick];
            return hitMeta[pick];
        }

        static bool SameName(string a, string b)
        {
            return a != null && b != null && string.Equals(a.Trim(), b.Trim(), StringComparison.OrdinalIgnoreCase);
        }

        // ---- 81 Tiles 2 ----

        static Type EightyOnePatches()
        {
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t;
                try { t = a.GetType("EightyOne2.Patches.GameAreaManagerPatches"); }
                catch (Exception) { continue; }
                if (t != null) return t;
            }
            return null;
        }

        // Whether 81 Tiles 2 is installed and switched on, for an answer written before a load.
        static string EightyOneState()
        {
            foreach (PluginManager.PluginInfo p in Singleton<PluginManager>.instance.GetPluginsInfo())
            {
                object mod;
                try { mod = p.userModInstance; }
                catch (Exception) { continue; }
                if (mod == null || mod.GetType().FullName != "EightyOne2.Mod") continue;
                return p.isEnabled ? "on" : "installed but off";
            }
            return EightyOnePatches() != null ? "loaded" : "not installed";
        }

        // ---- unlockall ----

        public static void Cmd_unlockall(string[] args, string[] lines, string outPath)
        {
            if (ToolManager.instance.m_properties.m_mode != ItemClass.Availability.Game)
            { Answer(outPath, Fail("not in a city (the Map Editor has no tiles to buy)")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, UnlockAllTiles()); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // On the simulation thread, where GameAreaTool and 81 Tiles 2 call UnlockArea.
        static string UnlockAllTiles()
        {
            GameAreaManager am = GameAreaManager.instance;
            TerrainManager tm = TerrainManager.instance;
            Type patches = EightyOnePatches();
            // 81 Tiles 2 at work: its patches are on, so the grid is 9 x 9 and MaxAreaCount says 81
            bool eightyOne = patches != null && am.m_areaGrid.Length == 81 && am.MaxAreaCount == 81;
            int w = eightyOne ? 9 : 5;
            int off = eightyOne ? 0 : 2;          // the tile grid's place in the 9 x 9 terrain patches
            int before = am.m_areaCount;
            PropertyInfo forceProp = eightyOne ? patches.GetProperty("ForceUnlocking", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic) : null;
            if (!eightyOne && am.MaxAreaCount < 25)
            {
                // what a mod does through IAreas.maxAreaCount (AreasWrapper clamps it to 25)
                if (am.m_AreasWrapper != null) am.m_AreasWrapper.maxAreaCount = 25;
                else am.m_maxAreaCount = 25;
            }
            int byGame = 0, forced = 0;
            try
            {
                if (forceProp != null) forceProp.SetValue(null, true, null);
                bool progress = true;
                for (int round = 0; progress && round <= w * w; round++)
                {
                    progress = false;
                    for (int z = 0; z < w; z++)
                    {
                        for (int x = 0; x < w; x++)
                        {
                            int index = z * w + x;
                            if (am.m_areaGrid[index] != 0) continue;
                            if (!Owned(am, w, x, z - 1) && !Owned(am, w, x - 1, z) && !Owned(am, w, x + 1, z) && !Owned(am, w, x, z + 1)) continue;
                            // UnlockArea takes a new detail patch without looking, so a tile
                            // whose patch already has one goes straight to ForceArea
                            bool hasDetail = tm.m_patches[(z + off) * 9 + (x + off)].m_simDetailIndex != 0;
                            if (!hasDetail && am.UnlockArea(index)) { byGame++; progress = true; }
                            else if (ForceArea(am, tm, w, off, x, z)) { forced++; progress = true; }
                        }
                    }
                }
            }
            finally
            {
                if (forceProp != null) forceProp.SetValue(null, false, null);
            }
            int left = 0;
            StringBuilder rows = new StringBuilder();
            for (int z = w - 1; z >= 0; z--)       // north row first
            {
                rows.Append(z < w - 1 ? "," : "").Append('"');
                for (int x = 0; x < w; x++)
                {
                    bool owned = am.m_areaGrid[z * w + x] != 0;
                    if (!owned) left++;
                    rows.Append(owned ? '#' : '.');
                }
                rows.Append('"');
            }
            return "{\"ok\":true,\"tiles\":" + am.m_areaCount + ",\"of\":" + (w * w)
                + ",\"before\":" + before + ",\"unlockedByGame\":" + byGame + ",\"forced\":" + forced
                + ",\"left\":" + left
                + ",\"eightyOneTiles\":" + (eightyOne ? "true" : "false")
                + ",\"eightyOneForce\":" + (forceProp != null ? "true" : "false")
                + ",\"maxAreaCount\":" + am.MaxAreaCount
                + ",\"detailPatches\":" + tm.m_detailPatchCount
                + ",\"rows\":[" + rows + "]}";
        }

        static bool Owned(GameAreaManager am, int w, int x, int z)
        {
            return x >= 0 && z >= 0 && x < w && z < w && am.m_areaGrid[z * w + x] != 0;
        }

        // What UnlockArea does after CanUnlock, for a tile the game refused: without 81 Tiles 2
        // that is a tile whose area milestone hasn't passed, and with or without it a tile whose
        // terrain patch already has its fine ground (a map saved after "detailpatch"), where
        // SetDetailedPatch has nothing left to hand out.
        static bool ForceArea(GameAreaManager am, TerrainManager tm, int w, int off, int x, int z)
        {
            int index = z * w + x;
            bool hasDetail = tm.m_patches[(z + off) * 9 + (x + off)].m_simDetailIndex != 0;
            if (!hasDetail && tm.m_detailPatchCount >= am.MaxAreaCount) return false;
            am.m_areaGrid[index] = ++am.m_areaCount;
            FieldInfo updated = typeof(GameAreaManager).GetField("m_areasUpdated", BindingFlags.Instance | BindingFlags.NonPublic);
            if (updated != null) updated.SetValue(am, true);
            float half = w * 0.5f;
            float x0 = (x - half) * 1920f, x1 = (x + 1 - half) * 1920f;
            float z0 = (z - half) * 1920f, z1 = (z + 1 - half) * 1920f;
            ZoneManager.instance.UpdateBlocks(new Quad2(new Vector2(x0, z0), new Vector2(x0, z1), new Vector2(x1, z1), new Vector2(x1, z0)));
            if (hasDetail || tm.SetDetailedPatch(x + off, z + off))
            {
                if (am.m_areaNotUnlocked != null) am.m_areaNotUnlocked.Deactivate();
                if (am.m_AreasWrapper != null) am.m_AreasWrapper.OnUnlockArea(x, z);
                return true;
            }
            am.m_areaCount--;
            am.m_areaGrid[index] = 0;
            return false;
        }

        // ---- money ----

        // savecity (name on the second line): save the running city as the game's Save Game panel
        // does, through SavePanel.SaveGame (public: it takes the snapshot and writes
        // <Saves>\<escaped name>.crp on a coroutine). Refuses a name whose file is there already.
        // Answers at once; poll ping or the file for the end of the save.
        public static void Cmd_savecity(string[] args, string[] lines, string outPath)
        {
            try
            {
                string name = lines.Length > 1 ? lines[1].Trim() : "";
                if (name.Length == 0) { Answer(outPath, Fail("savecity takes the city save's name on the second line")); return; }
                if (Ping_Mode() != "Game") { Answer(outPath, Fail("not in a city")); return; }
                if (SavePanel.isSaving) { Answer(outPath, Fail("a save is already running")); return; }
                string path = Path.Combine(DataLocation.saveLocation, PathEscaper.Escape(name) + PackageManager.packageExtension);
                if (File.Exists(path)) { Answer(outPath, Fail("a save called " + name + " is there already: " + path)); return; }
                SavePanel panel = UIView.library.Get<SavePanel>("SavePanel");
                if (panel == null) { Answer(outPath, Fail("the game's SavePanel was not found")); return; }
                bool started = panel.SaveGame(name);
                Answer(outPath, "{\"ok\":" + (started ? "true" : "false") + ",\"started\":" + (started ? "true" : "false")
                    + ",\"file\":" + Q(path) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // plugins [text]
        //     Every mod the game knows: name, its folder, Workshop id, whether it is on (the
        //     Content Manager's tick, PluginInfo.isEnabledNoOverride) and the class of its IUserMod.
        //     The text, if given, filters on name, folder or class.
        // pluginenable id|text 0|1
        //     Ticks or unticks one mod in the Content Manager: the saved setting
        //     "<name><folder hash>.enabled" in the asset state file, the same one PluginInfo.isEnabled
        //     writes, then saves the settings file. It does not call the mod's OnEnabled, so it takes
        //     effect at the next start of the game. Refused unless exactly one mod matches.
        static List<PluginManager.PluginInfo> MatchPlugins(string filter)
        {
            List<PluginManager.PluginInfo> got = new List<PluginManager.PluginInfo>();
            foreach (PluginManager.PluginInfo p in Singleton<PluginManager>.instance.GetPluginsInfo())
            {
                string cls = "";
                try { cls = p.userModInstance != null ? p.userModInstance.GetType().FullName : ""; } catch (Exception) { }
                string id = p.publishedFileID.ToString();
                if (filter.Length == 0 || id == filter
                    || (p.name ?? "").IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0
                    || (p.modPath ?? "").IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0
                    || cls.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0)
                    got.Add(p);
            }
            return got;
        }

        static string PluginJson(PluginManager.PluginInfo p)
        {
            string cls = null;
            try { cls = p.userModInstance != null ? p.userModInstance.GetType().FullName : null; } catch (Exception) { }
            return "{\"name\":" + Q(p.name) + ",\"path\":" + Q(p.modPath) + ",\"id\":" + Q(p.publishedFileID.ToString())
                + ",\"on\":" + (p.isEnabledNoOverride ? "true" : "false") + ",\"onNow\":" + (p.isEnabled ? "true" : "false")
                + ",\"class\":" + Q(cls) + "}";
        }

        public static void Cmd_plugins(string[] args, string[] lines, string outPath)
        {
            try
            {
                StringBuilder b = new StringBuilder("{\"ok\":true,\"plugins\":[");
                bool first = true;
                foreach (PluginManager.PluginInfo p in MatchPlugins(string.Join(" ", args)))
                {
                    b.Append(first ? "" : ",").Append(PluginJson(p));
                    first = false;
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        public static void Cmd_pluginenable(string[] args, string[] lines, string outPath)
        {
            try
            {
                if (args.Length < 2 || (args[args.Length - 1] != "0" && args[args.Length - 1] != "1"))
                { Answer(outPath, Fail("pluginenable id|text 0|1")); return; }
                bool on = args[args.Length - 1] == "1";
                string filter = string.Join(" ", args, 0, args.Length - 1);
                List<PluginManager.PluginInfo> got = MatchPlugins(filter);
                if (got.Count != 1) { Answer(outPath, Fail(got.Count + " mods match \"" + filter + "\"")); return; }
                PluginManager.PluginInfo p = got[0];
                string file = PluginManager.assetStateSettingsFile;
                if (string.IsNullOrEmpty(file)) { Answer(outPath, Fail("no asset state settings file")); return; }
                string key = string.Concat(p.name + p.modPath.GetHashCode(), ".enabled");
                bool was = p.isEnabledNoOverride;
                new SavedBool(key, file, false).value = on;
                SettingsFile sf = GameSettings.FindSettingsFileByName(file);
                if (sf != null) sf.MarkDirty();
                GameSettings.SaveAll();
                Answer(outPath, "{\"ok\":true,\"was\":" + (was ? "true" : "false") + ",\"now\":" + (on ? "true" : "false")
                    + ",\"key\":" + Q(key) + ",\"file\":" + Q(file) + ",\"saved\":" + (sf != null ? "true" : "false")
                    + ",\"plugin\":" + PluginJson(p) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        public static void Cmd_money(string[] args, string[] lines, string outPath)
        {
            if (ToolManager.instance.m_properties.m_mode != ItemClass.Availability.Game)
            { Answer(outPath, Fail("not in a city")); return; }
            long amount = 0;
            bool set = args.Length > 0;
            if (set && !long.TryParse(args[0], System.Globalization.NumberStyles.Integer, Inv, out amount))
            { Answer(outPath, Fail("money takes a whole number")); return; }
            if (set && (amount < 0 || amount > long.MaxValue / 100))
            { Answer(outPath, Fail("money must be between 0 and " + (long.MaxValue / 100))); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    EconomyManager em = EconomyManager.instance;
                    long before = em.InternalCashAmount;
                    if (set)
                    {
                        BindingFlags f = BindingFlags.Instance | BindingFlags.NonPublic;
                        FieldInfo cash = typeof(EconomyManager).GetField("m_cashAmount", f);
                        FieldInfo shown = typeof(EconomyManager).GetField("m_lastCashAmount", f);
                        if (cash == null || shown == null) { Answer(outPath, Fail("EconomyManager has no m_cashAmount or m_lastCashAmount")); return; }
                        long cents = amount * 100;
                        cash.SetValue(em, cents);
                        // as EconomyManager's own update does, so the interface shows it at once
                        shown.SetValue(em, em.m_EconomyWrapper != null ? em.m_EconomyWrapper.OnUpdateMoneyAmount(cents) : cents);
                    }
                    Answer(outPath, "{\"ok\":true,\"set\":" + (set ? "true" : "false")
                        + ",\"cash\":" + (em.InternalCashAmount / 100)
                        + ",\"before\":" + (before / 100)
                        + ",\"shown\":" + (em.LastCashAmount / 100)
                        + ",\"unlimited\":" + (em.LastCashAmount == long.MaxValue ? "true" : "false") + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
            // electricroads [0|1]   81 Tiles 2's "Electric roads" option (roads with car lanes carry
        // power, as cables would): its static ExpandedElectricityManager.s_electricRoads, which the
        // expanded electricity simulation reads every step, so a change takes effect at once. The
        // option panel's tick and EightyOneTiles.xml are the mod's own; this sets the running value only.
        public static void Cmd_electricroads(string[] args, string[] lines, string outPath)
        {
            try
            {
                Type t = null;
                foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
                {
                    t = asm.GetType("EightyOne2.Patches.ExpandedElectricityManager", false);
                    if (t != null) break;
                }
                if (t == null) { Answer(outPath, Fail("81 Tiles 2 (EightyOne2) is not loaded")); return; }
                FieldInfo f = t.GetField("s_electricRoads", BindingFlags.Static | BindingFlags.NonPublic | BindingFlags.Public);
                if (f == null) { Answer(outPath, Fail("no s_electricRoads field in " + t.FullName)); return; }
                bool before = (bool)f.GetValue(null);
                if (args.Length > 0) f.SetValue(null, args[0] == "1" || args[0] == "on" || args[0] == "true");
                bool after = (bool)f.GetValue(null);
                Answer(outPath, "{\"ok\":true,\"before\":" + (before ? "true" : "false") + ",\"electricRoads\":" + (after ? "true" : "false") + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
