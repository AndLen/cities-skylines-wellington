// save: save the map from the Map Editor, the way the editor's own autosave does. See
// Handlers.cs for how commands arrive.
//
//   save [overwrite] [name ...]   save the map as name (by default "Wellington" and the date
//                                 and time, so each save is a new file) in the game's Maps folder
//                                 (%LOCALAPPDATA%\Colossal Order\Cities_Skylines\Maps). The name
//                                 is also the map's name in the game's lists. A name already used
//                                 is refused unless "overwrite" comes first; then the old file is
//                                 copied aside first, to <name>.crp.<date and time>.bak.
//
// How the game saves a map, read from its own code (SaveMapPanel, LoadingManager):
//   - SaveMapPanel.AutoSave(name) is public and skips the dialog and the overwrite question. The
//     editor's autosave timer calls it with "AutoSave" (LoadingManager.AutoSaveTimer), so that
//     name is refused here, or the timer would overwrite it.
//   - It starts the private SaveMap coroutine, which has LoadingManager.SaveLevel serialise the
//     simulation on the simulation thread, between frames, into a temporary file, then packs it
//     into <Maps>\<escaped name>.crp on a background task. SaveMapPanel.isSaving is true from
//     AutoSave until that task ends. The map's display name is the private m_LastMapName, which
//     the public static SaveMapPanel.lastLoadedAsset sets.
//   - If the packing fails, the game deletes the .crp it was writing, which is why an old file
//     is copied aside before it is overwritten.
//   - A "system map" (m_metaData.m_SystemMap) saves over the game's own Maps\CO.crp instead, so
//     that is refused.
//   - No preview picture is attached: the panel only fetches snapshots when it is shown. The map
//     saves and loads; it just has the default preview.
//   - The serialising happens between simulation actions, so a save in the middle of a mod job
//     (a build, an outside connect) would catch it half done. The command refuses while any of
//     the mod's waiting jobs is still running.
//
// The answer comes when the file has been written, with its path and size.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.IO;
using ColossalFramework;
using ColossalFramework.IO;
using ColossalFramework.Packaging;
using ColossalFramework.UI;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const double SaveTimeoutSeconds = 300;

        public static void Cmd_save(string[] args, string[] lines, string outPath)
        {
            try
            {
                bool overwrite = args.Length > 0 && string.Equals(args[0], "overwrite", StringComparison.OrdinalIgnoreCase);
                string name = string.Join(" ", args, overwrite ? 1 : 0, args.Length - (overwrite ? 1 : 0)).Trim();
                if (name.Length == 0) name = "Wellington " + DateTime.Now.ToString("yyyy-MM-dd HHmm", Inv);
                if (string.Equals(name, "AutoSave", StringComparison.OrdinalIgnoreCase))
                { Answer(outPath, Fail("the editor's autosave timer writes AutoSave; choose another name")); return; }
                if (ToolManager.instance.m_properties == null || ToolManager.instance.m_properties.m_mode != ItemClass.Availability.MapEditor)
                { Answer(outPath, Fail("not in the Map Editor")); return; }
                SimulationManager sm = SimulationManager.instance;
                if (sm.m_metaData != null && sm.m_metaData.m_SystemMap)
                { Answer(outPath, Fail("this is one of the game's own maps (a system map), which saves over Maps\\CO.crp; refused")); return; }
                if (LoadingManager.instance.m_currentlyLoading) { Answer(outPath, Fail("the game is loading")); return; }
                if (SaveMapPanel.isSaving) { Answer(outPath, Fail("a save is already running")); return; }
                if (jobs.Count > 0)
                { Answer(outPath, Fail(jobs.Count + " mod job(s) still running (a build or outside connect); wait for them to answer first")); return; }
                // 81 Tiles 2 widens the managers' grids (450 cells a side for 256) when a city loads
                // and leaves them wide for the rest of the session. A map saved then has too many
                // values in ImmaterialResourceManager's block, and no session can read it past
                // that point: it loads with no network ("Wellington 1.5x residential 2",
                // 7 December 2026). The game's own grids divide by 256 * 256.
                System.Reflection.FieldInfo lf = typeof(ImmaterialResourceManager).GetField("m_localFinalResources",
                    System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Public);
                ushort[] lfr = lf != null ? lf.GetValue(ImmaterialResourceManager.instance) as ushort[] : null;
                if (lfr != null && lfr.Length % 65536 != 0)
                { Answer(outPath, Fail("81 Tiles 2 has widened this session's grids (a city was loaded earlier), and a map saved now cannot be read back; restart the game, open the map with editmap and save before loading any city")); return; }
                SaveMapPanel panel = UIView.library.Get<SaveMapPanel>("SaveMapPanel");
                if (panel == null)
                { Answer(outPath, Fail("the game has no Save Map panel yet; open the editor's Save dialog once, close it, and try again")); return; }

                string path = Path.Combine(DataLocation.mapLocation, PathEscaper.Escape(name) + PackageManager.packageExtension);
                string backup = null;
                DateTime before = DateTime.MinValue;
                if (File.Exists(path))
                {
                    if (!overwrite)
                    { Answer(outPath, Fail("a map called " + name + " already exists (" + path + "); say \"save overwrite " + name + "\" to replace it")); return; }
                    backup = path + "." + DateTime.Now.ToString("yyyyMMdd-HHmmss", Inv) + ".bak";
                    File.Copy(path, backup, true);
                    before = File.GetLastWriteTimeUtc(path);
                }

                SaveMapPanel.lastLoadedAsset = name;   // the map's name in the game's lists
                panel.AutoSave(name);
                if (!SaveMapPanel.isSaving)
                { Answer(outPath, Fail("the game did not start the save (see output_log.txt)")); return; }

                DateTime started = DateTime.Now;
                Job job = new Job();
                job.Frames = 2;
                job.Step = delegate
                {
                    double secs = (DateTime.Now - started).TotalSeconds;
                    if (SaveMapPanel.isSaving && secs < SaveTimeoutSeconds) return false;
                    bool written = File.Exists(path) && File.GetLastWriteTimeUtc(path) > before;
                    if (!written)
                    {
                        string why = SaveMapPanel.isSaving ? "still saving after " + SaveTimeoutSeconds + " s" : "the save ended without writing the file";
                        Answer(outPath, Fail(why + ": " + path + " (see output_log.txt)"
                            + (backup != null ? "; the old file is in " + backup : "")));
                        return true;
                    }
                    Answer(outPath, "{\"ok\":true,\"name\":" + Q(name) + ",\"path\":" + Q(path)
                        + ",\"bytes\":" + new FileInfo(path).Length
                        + ",\"seconds\":" + secs.ToString("0.#", Inv)
                        + ",\"backup\":" + Q(backup) + "}");
                    return true;
                };
                jobs.Add(job);
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
