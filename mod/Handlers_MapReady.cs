// Getting a map ready for the Workshop (27 December 2026).
//
// starttile [X Z]   the starting square in the game's 5 by 5 grid of 1920 m squares, counted from 0
//                   at the south-west (GameAreaManager.SetStartTile); without numbers, only reads it
// mapreqs           what the Save Map panel checks before it allows Publish
//                   (SaveMapPanel.UpdateRequirements), the unlockable resources, the theme, the side
//                   of the road, and the DLC, content pack or Workshop item each kind of building
//                   and net piece in the map needs, with how many there are
// mapsave           line 2: file name; line 3: the map's name in the game's lists; line 4 (may be
//                   empty): a PNG for the preview. Saves with Publish ticked, as the panel's own Save
//                   button does (SaveMapPanel.SaveRoutine), so New Game lists the map. This writes a
//                   local file only; nothing is uploaded. Refuses a file name already used, and
//                   refuses if the game's requirements are not met.
using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework.IO;
using ColossalFramework.Packaging;
using ColossalFramework.UI;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_starttile(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    int x, z;
                    if (args.Length >= 2)
                    {
                        x = int.Parse(args[0]); z = int.Parse(args[1]);
                        if (x < 0 || x > 4 || z < 0 || z > 4) { Answer(outPath, Fail("starttile takes two numbers from 0 to 4")); return; }
                        GameAreaManager.instance.SetStartTile(x, z);
                    }
                    GameAreaManager.instance.GetStartTile(out x, out z);
                    Answer(outPath, "{\"ok\":true,\"x\":" + x + ",\"z\":" + z + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static void MrCount(Dictionary<string, int> d, string k) { int n; d.TryGetValue(k, out n); d[k] = n + 1; }

        static string MrNeeds(PrefabInfo p)
        {
            List<string> need = new List<string>();
            if (p.m_requiredExpansion != SteamHelper.ExpansionBitMask.None) need.Add(p.m_requiredExpansion.ToString());
            if (p.m_requiredModderPack1 != SteamHelper.ModderPackBitMask1.None) need.Add(p.m_requiredModderPack1.ToString());
            if (p.m_requiredModderPack2 != SteamHelper.ModderPackBitMask2.None) need.Add(p.m_requiredModderPack2.ToString());
            if (p.m_dlcRequired != SteamHelper.DLC_BitMask.None) need.Add("dlc:" + p.m_dlcRequired);
            if (p.m_isCustomContent) need.Add("custom");
            return string.Join("+", need.ToArray());
        }

        static string MrDict(Dictionary<string, int> d)
        {
            StringBuilder b = new StringBuilder("{");
            foreach (KeyValuePair<string, int> k in d) { if (b.Length > 1) b.Append(","); b.Append(Q(k.Key)).Append(":").Append(k.Value); }
            return b.Append("}").ToString();
        }

        static void MrOutside(ItemClass.Service s, ItemClass.SubService ss, out int a, out int b)
        { BuildingManager.instance.CalculateOutsideConnectionCount(s, ss, out a, out b); }

        // the panel's own test: water to be had, and a road both in and out
        static bool MrFit(out uint water, out int roadA, out int roadB)
        {
            uint ore, oil, forest, fertility;
            NaturalResourceManager.instance.CalculateUnlockableResources(out ore, out oil, out forest, out fertility, out water);
            MrOutside(ItemClass.Service.Road, ItemClass.SubService.None, out roadA, out roadB);
            return water != 0 && roadA != 0 && roadB != 0;
        }

        public static void Cmd_mapreqs(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    int x, z, a, b2; uint water, ore, oil, forest, fertility, w2;
                    GameAreaManager.instance.GetStartTile(out x, out z);
                    NaturalResourceManager.instance.GetTileResources(x, z, out ore, out oil, out forest, out fertility, out w2);
                    bool fit = MrFit(out water, out a, out b2);
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"publishable\":" + (fit ? "true" : "false")
                        + ",\"startTile\":[" + x + "," + z + "],\"waterInStartTile\":" + w2 + ",\"water\":" + water
                        + ",\"road\":[" + a + "," + b2 + "]");
                    MrOutside(ItemClass.Service.PublicTransport, ItemClass.SubService.PublicTransportTrain, out a, out b2);
                    b.Append(",\"train\":[" + a + "," + b2 + "]");
                    MrOutside(ItemClass.Service.PublicTransport, ItemClass.SubService.PublicTransportShip, out a, out b2);
                    b.Append(",\"ship\":[" + a + "," + b2 + "]");
                    MrOutside(ItemClass.Service.PublicTransport, ItemClass.SubService.PublicTransportPlane, out a, out b2);
                    b.Append(",\"plane\":[" + a + "," + b2 + "]");
                    NaturalResourceManager.instance.CalculateUnlockableResources(out ore, out oil, out forest, out fertility, out water);
                    b.Append(",\"ore\":" + ore + ",\"oil\":" + oil + ",\"forest\":" + forest + ",\"fertility\":" + fertility);
                    SimulationMetaData md = SimulationManager.instance.m_metaData;
                    b.Append(",\"environment\":" + Q(md.m_environment) + ",\"theme\":" + Q(md.m_MapThemeMetaData != null ? md.m_MapThemeMetaData.name : null)
                        + ",\"invertTraffic\":" + Q(md.m_invertTraffic.ToString()));
                    Dictionary<string, int> need = new Dictionary<string, int>(), all = new Dictionary<string, int>();
                    Building[] bs = BuildingManager.instance.m_buildings.m_buffer;
                    for (int i = 1; i < bs.Length; i++)
                    {
                        if ((bs[i].m_flags & Building.Flags.Created) == 0 || bs[i].Info == null) continue;
                        MrCount(all, bs[i].Info.name);
                        string n = MrNeeds(bs[i].Info);
                        if (n.Length > 0) MrCount(need, n + ": " + bs[i].Info.name);
                    }
                    NetSegment[] ss = NetManager.instance.m_segments.m_buffer;
                    for (int i = 1; i < ss.Length; i++)
                    {
                        if ((ss[i].m_flags & NetSegment.Flags.Created) == 0 || ss[i].Info == null) continue;
                        string n = MrNeeds(ss[i].Info);
                        if (n.Length > 0) MrCount(need, n + ": " + ss[i].Info.name);
                    }
                    TreeInstance[] ts = TreeManager.instance.m_trees.m_buffer;
                    for (int i = 1; i < ts.Length; i++)
                    {
                        if (ts[i].m_flags == 0 || ts[i].Info == null) continue;
                        string n = MrNeeds(ts[i].Info);
                        if (n.Length > 0) MrCount(need, n + ": " + ts[i].Info.name);
                    }
                    b.Append(",\"needs\":" + MrDict(need) + ",\"buildings\":" + MrDict(all) + "}");
                    Answer(outPath, b.ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_mapsave(string[] args, string[] lines, string outPath)
        {
            try
            {
                List<string> given = new List<string>();
                for (int i = 0; i < lines.Length; i++) given.Add(lines[i].Trim());
                if (given.Count > 0 && given[0].StartsWith("mapsave")) given.RemoveAt(0);
                if (given.Count < 2 || given[0].Length == 0 || given[1].Length == 0)
                { Answer(outPath, Fail("mapsave takes the file name, the map's name and a preview PNG on lines 2 to 4")); return; }
                string file = given[0], shown = given[1], png = given.Count > 2 ? given[2] : "";
                if (file == "AutoSave") { Answer(outPath, Fail("the editor's autosave timer writes AutoSave; choose another name")); return; }
                if (ToolManager.instance.m_properties == null || ToolManager.instance.m_properties.m_mode != ItemClass.Availability.MapEditor)
                { Answer(outPath, Fail("not in the Map Editor")); return; }
                if (SimulationManager.instance.m_metaData.m_SystemMap) { Answer(outPath, Fail("a system map; refused")); return; }
                if (LoadingManager.instance.m_currentlyLoading || SaveMapPanel.isSaving || jobs.Count > 0)
                { Answer(outPath, Fail("the game is loading, saving or still running a mod job")); return; }
                FieldInfo lf = typeof(ImmaterialResourceManager).GetField("m_localFinalResources", BindingFlags.Instance | BindingFlags.NonPublic | BindingFlags.Public);
                ushort[] lfr = lf != null ? lf.GetValue(ImmaterialResourceManager.instance) as ushort[] : null;
                if (lfr != null && lfr.Length % 65536 != 0)
                { Answer(outPath, Fail("81 Tiles 2 has widened this session's grids; see save")); return; }
                if (png.Length > 0 && !File.Exists(png)) { Answer(outPath, Fail("no picture " + png)); return; }
                uint water; int ra, rb;
                if (!MrFit(out water, out ra, out rb))
                { Answer(outPath, Fail("the game would not allow Publish: water " + water + ", road connections " + ra + " and " + rb)); return; }
                string path = Path.Combine(DataLocation.mapLocation, PathEscaper.Escape(file) + PackageManager.packageExtension);
                if (File.Exists(path)) { Answer(outPath, Fail("a map called " + file + " already exists (" + path + ")")); return; }
                SaveMapPanel panel = UIView.library.Get<SaveMapPanel>("SaveMapPanel");
                if (panel == null) { Answer(outPath, Fail("the game has no Save Map panel yet")); return; }
                BindingFlags priv = BindingFlags.Instance | BindingFlags.NonPublic;
                FieldInfo fp = typeof(SaveMapPanel).GetField("m_SnapshotPaths", priv), fc = typeof(SaveMapPanel).GetField("m_CurrentSnapshot", priv);
                MethodInfo save = typeof(SaveMapPanel).GetMethod("SaveRoutine", priv, null, new Type[] { typeof(string), typeof(string), typeof(bool) }, null);
                if (fp == null || fc == null || save == null) { Answer(outPath, Fail("the game's save panel has changed")); return; }
                List<string> shots = (List<string>)fp.GetValue(panel);
                // other mods' settings in the map (Traffic Manager's options and the like) would reach
                // everyone who plays it, so only the bridge's own data stays
                List<string> dropped = new List<string>();
                foreach (string k in new List<string>(SimulationManager.instance.m_serializableDataStorage.Keys))
                    if (!k.StartsWith("WellingtonBridge")) { SimulationManager.instance.m_serializableDataStorage.Remove(k); dropped.Add(k); }
                shots.Clear();
                if (png.Length > 0) shots.Add(png);
                fc.SetValue(panel, 0);
                save.Invoke(panel, new object[] { file, shown, true });
                DateTime started = DateTime.Now;
                Job job = new Job();
                job.Frames = 2;
                job.Step = delegate
                {
                    double secs = (DateTime.Now - started).TotalSeconds;
                    if (SaveMapPanel.isSaving && secs < SaveTimeoutSeconds) return false;
                    if (SaveMapPanel.isSaving || !File.Exists(path)) { Answer(outPath, Fail("the save did not finish: " + path + " (see output_log.txt)")); return true; }
                    Answer(outPath, "{\"ok\":true,\"name\":" + Q(file) + ",\"path\":" + Q(path) + ",\"bytes\":" + new FileInfo(path).Length
                        + ",\"droppedModData\":" + Q(string.Join(", ", dropped.ToArray())) + "}");
                    return true;
                };
                jobs.Add(job);
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
