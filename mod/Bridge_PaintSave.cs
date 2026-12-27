// Saved paint: keeps the ground's painted surface (gravel, ruined ground, field, pavement) in a
// saved map or city, and paints it back when the map or city is loaded.
//
// Why it is needed, from the decompiled game:
//  - The surface grid is TerrainManager.RawSurface (the private m_rawSurface), 1080 x 1080 cells
//    of 16 m, index j x 1080 + i, six bytes a cell (clipped, ruined, gravel, field, pavementA,
//    pavementB). TerrainManager allocates it once in Awake and nothing in the game writes it,
//    clears it or saves it: TerrainManager.Data saves the heights, the dirt buffer and three
//    guides, nothing else. So painted ground is lost at a restart, and stays in memory when
//    another map is loaded in the same run.
//  - Mods keep their own data through ICities' ISerializableDataExtension. The game keeps a
//    dictionary of named byte arrays (SimulationManager.m_serializableDataStorage) and writes it
//    at the end of SimulationManager.Data, after the managers' data. OnSaveData runs at the very
//    start of SimulationManager.Data.Serialize, on the simulation thread, for a map saved in the
//    editor (by hand, by its autosave or by game.py save) and for a city alike, so whatever is
//    put in the dictionary there goes into the file.
//  - Loading reads the dictionary back in SimulationManager.Data.Deserialize (clearing it
//    first). A map or city saved without this data simply has no entry. A game without this
//    mod keeps the entry as unknown bytes, ignores it and writes it out again unchanged when it
//    saves, so nothing breaks and the paint comes back once the mod is there again.
//  - OnLoadData runs in SimulationManager.LateUpdateData, on the simulation thread, at the end of
//    LoadingManager.LoadSimulationData. By then every manager's UpdateData has run, which in
//    TerrainManager means the whole ground has been redrawn in 81 patches of 120 cells and,
//    in a city, GameAreaManager has marked the bought tiles detailed; and TerrainManager's
//    LateUpdateData has waited until all 81 render patches exist. The loading screen is still
//    up (LoadLevelComplete comes later), so paint put back here is there when the player first
//    sees the map.
//  - "New map" in the editor loads no file, so the dictionary still holds the previous map's
//    entries; the paint is only put back in modes that read a file (see Applies).
//
// How the paint is put back: the saved cells are written into RawSurface, then the ground is
// redrawn with TerrainModify.UpdateArea(..., surface: true), one 120-cell patch at a time (it
// keeps only 128 cells a side of whatever it is given), for each patch that has paint or changed.
// In the Map Editor and on unbought land the ground is drawn from RawSurface, so that is enough.
// A city's bought tiles draw a separate 4 m grid that only the game's managers paint, so before
// the redraw this asks the handlers library (Handlers_PaintSave.cs, PsLayerForLoad) to register
// its PtSurfaceLayer, which paints RawSurface into that grid; if no handlers library can be
// found, the paint still shows outside bought tiles and game.py surfacelayer puts it in them.
//
// What is stored, under the name in DataId: "WBSP", a format byte (1), the grid's width and
// height as varints, a byte with one bit for each of the six surfaces that has any paint
// (bit 0 clipped up to bit 5 pavementB), then for each of those surfaces: its number of painted
// cells and the byte length of its run list (both varints), and the run list, which walks the
// grid in index order as pairs of runs: a varint count of unpainted cells, a varint count of
// painted cells, and those cells' values. Only painted cells cost anything: the gravel and
// ruined batches of make_paint.py (21 500 cells) come to 40 kB, encoded in about 30 ms. When
// nothing is painted the entry is removed, so clearing the paint and saving leaves the map
// without it.
//
// Written for C# 3 and .NET 3.5, like Bridge.cs. Compiled into the bridge library (loaded when
// the game starts), because the game only looks for ISerializableDataExtension in mods it
// loaded itself; a change here needs a game restart.

using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework;
using ICities;
using UnityEngine;

namespace WellingtonBridge
{
    public class PaintSave : SerializableDataExtensionBase
    {
        public const string DataId = "WellingtonBridge.SurfacePaint";
        public const int Format = 1;
        const int Res = 1080;              // TerrainManager.RAW_RESOLUTION
        const int Block = 120;             // cells a side of one terrain patch
        public static readonly string[] Names = { "clipped", "ruined", "gravel", "field", "pavementA", "pavementB" };

        static readonly object statsLock = new object();
        static string lastSave = "null";
        static string lastLoad = "null";

        // ---- the game's calls ----

        public override void OnSaveData()
        {
            DateTime t0 = DateTime.Now;
            string mode = ModeName();
            try
            {
                TerrainManager.SurfaceCell[] raw = Singleton<TerrainManager>.instance.RawSurface;
                int[] counts = new int[6];
                byte[] data = Encode(raw, counts);
                if (data == null) serializableDataManager.EraseData(DataId);
                else serializableDataManager.SaveData(DataId, data);
                string json = "{\"time\":" + Bridge.Quote(t0.ToString("s")) + ",\"mode\":" + Bridge.Quote(mode) +
                              ",\"saved\":" + (data != null ? "true" : "false") + ",\"bytes\":" + (data == null ? 0 : data.Length) +
                              ",\"cells\":" + CountsJson(counts) + ",\"ms\":" + Ms(t0) + "}";
                lock (statsLock) lastSave = json;
                Debug.Log("[WellingtonBridge] paint save: " + json);
            }
            catch (Exception e)
            {
                lock (statsLock) lastSave = "{\"time\":" + Bridge.Quote(t0.ToString("s")) + ",\"mode\":" + Bridge.Quote(mode) +
                                            ",\"error\":" + Bridge.Quote(e.ToString()) + "}";
                Debug.Log("[WellingtonBridge] paint save failed: " + e);
            }
        }

        public override void OnLoadData()
        {
            DateTime t0 = DateTime.Now;
            string mode = ModeName();
            StringBuilder j = new StringBuilder("{\"time\":").Append(Bridge.Quote(t0.ToString("s"))).Append(",\"mode\":").Append(Bridge.Quote(mode));
            try
            {
                TerrainManager.SurfaceCell[] raw = Singleton<TerrainManager>.instance.RawSurface;
                int before = 0;
                for (int i = 0; i < raw.Length; i++) if (Painted(raw, i)) before++;
                j.Append(",\"paintedBefore\":").Append(before);
                if (!Applies())
                {
                    j.Append(",\"applied\":false,\"reason\":\"this mode loads no map or city file\"");
                }
                else
                {
                    byte[] data = serializableDataManager.LoadData(DataId);
                    if (data == null)
                    {
                        j.Append(",\"applied\":false,\"found\":false,\"reason\":\"saved without paint; the ground was left as it was\"");
                    }
                    else
                    {
                        int[] counts = new int[6];
                        byte[][] planes;
                        string problem = Decode(data, counts, out planes);
                        j.Append(",\"found\":true,\"bytes\":").Append(data.Length);
                        if (problem != null)
                        {
                            j.Append(",\"applied\":false,\"error\":").Append(Bridge.Quote(problem));
                        }
                        else
                        {
                            bool[] dirty = new bool[81];
                            int changed = Apply(raw, planes, dirty);
                            string layer = RegisterLayer();
                            int redrawn = Redraw(dirty);
                            j.Append(",\"applied\":true,\"cells\":").Append(CountsJson(counts))
                             .Append(",\"cellsChanged\":").Append(changed)
                             .Append(",\"blocksRedrawn\":").Append(redrawn)
                             .Append(",\"layer\":").Append(layer);
                        }
                    }
                }
            }
            catch (Exception e)
            {
                j.Append(",\"error\":").Append(Bridge.Quote(e.ToString()));
            }
            string json = j.Append(",\"ms\":").Append(Ms(t0)).Append("}").ToString();
            lock (statsLock) lastLoad = json;
            Debug.Log("[WellingtonBridge] paint load: " + json);
        }

        // what was last saved and loaded in this run of the game, for the handlers' paintsaved command
        public static string Report()
        {
            lock (statsLock)
                return "{\"dataId\":" + Bridge.Quote(DataId) + ",\"format\":" + Format + ",\"lastSave\":" + lastSave + ",\"lastLoad\":" + lastLoad + "}";
        }

        // ---- the format ----

        static byte Get(TerrainManager.SurfaceCell[] a, int i, int k)
        {
            switch (k)
            {
                case 0: return a[i].m_clipped;
                case 1: return a[i].m_ruined;
                case 2: return a[i].m_gravel;
                case 3: return a[i].m_field;
                case 4: return a[i].m_pavementA;
                default: return a[i].m_pavementB;
            }
        }

        static bool Painted(TerrainManager.SurfaceCell[] a, int i)
        {
            return (a[i].m_clipped | a[i].m_ruined | a[i].m_gravel | a[i].m_field | a[i].m_pavementA | a[i].m_pavementB) != 0;
        }

        static void WriteVar(Stream s, int v)
        {
            uint u = (uint)v;
            while (u >= 0x80) { s.WriteByte((byte)(u | 0x80)); u >>= 7; }
            s.WriteByte((byte)u);
        }

        // reads a varint at pos, moving pos on; -1 if it runs off the end or is too long
        static int ReadVar(byte[] d, ref int pos, int end)
        {
            int v = 0;
            for (int shift = 0; shift < 32; shift += 7)
            {
                if (pos >= end) return -1;
                byte b = d[pos++];
                v |= (b & 0x7f) << shift;
                if ((b & 0x80) == 0) return v < 0 ? -1 : v;
            }
            return -1;
        }

        // The grid as stored data, filling counts with the painted cells of each surface; null when
        // nothing is painted. Public so that the handlers can say what a save would write now.
        public static byte[] Encode(TerrainManager.SurfaceCell[] raw, int[] counts)
        {
            int n = raw.Length;
            if (n != Res * Res) throw new Exception("the surface grid has " + n + " cells, not " + Res * Res);
            MemoryStream[] planes = new MemoryStream[6];
            int mask = 0;
            for (int k = 0; k < 6; k++)
            {
                MemoryStream p = new MemoryStream();
                int at = 0, count = 0;
                while (at < n)
                {
                    int z = at;
                    while (z < n && Get(raw, z, k) == 0) z++;
                    int l = z;
                    while (l < n && Get(raw, l, k) != 0) l++;
                    WriteVar(p, z - at);
                    WriteVar(p, l - z);
                    for (int i = z; i < l; i++) p.WriteByte(Get(raw, i, k));
                    count += l - z;
                    at = l;
                }
                counts[k] = count;
                if (count > 0) { mask |= 1 << k; planes[k] = p; }
            }
            if (mask == 0) return null;
            MemoryStream s = new MemoryStream();
            s.WriteByte((byte)'W'); s.WriteByte((byte)'B'); s.WriteByte((byte)'S'); s.WriteByte((byte)'P');
            s.WriteByte((byte)Format);
            WriteVar(s, Res);
            WriteVar(s, Res);
            s.WriteByte((byte)mask);
            for (int k = 0; k < 6; k++)
            {
                if (planes[k] == null) continue;
                WriteVar(s, counts[k]);
                WriteVar(s, (int)planes[k].Length);
                planes[k].WriteTo(s);
            }
            return s.ToArray();
        }

        // Reads stored data into six planes of Res x Res bytes (null for a surface with no paint) and
        // the painted cell counts. Returns a description of the problem, or null if all is well. It
        // checks everything before anything is changed, so bad data changes nothing.
        public static string Decode(byte[] d, int[] counts, out byte[][] planes)
        {
            planes = new byte[6][];
            if (d.Length < 8 || d[0] != 'W' || d[1] != 'B' || d[2] != 'S' || d[3] != 'P') return "not surface paint data";
            if (d[4] != Format) return "format " + d[4] + ", this mod reads format " + Format;
            int pos = 5;
            int w = ReadVar(d, ref pos, d.Length), h = ReadVar(d, ref pos, d.Length);
            if (w != Res || h != Res) return "a " + w + " x " + h + " grid, the game's is " + Res + " x " + Res;
            if (pos >= d.Length) return "cut short";
            int mask = d[pos++];
            if ((mask & ~0x3f) != 0) return "unknown surfaces in the mask " + mask;
            int n = Res * Res;
            for (int k = 0; k < 6; k++)
            {
                counts[k] = 0;
                if ((mask & (1 << k)) == 0) continue;
                int want = ReadVar(d, ref pos, d.Length);
                int len = ReadVar(d, ref pos, d.Length);
                if (want < 0 || len < 0 || len > d.Length - pos) return Names[k] + ": cut short";
                int end = pos + len;
                byte[] p = new byte[n];
                int at = 0, count = 0;
                while (pos < end)
                {
                    int zeros = ReadVar(d, ref pos, end);
                    int lit = ReadVar(d, ref pos, end);
                    if (zeros < 0 || lit < 0 || zeros > n - at || lit > n - at - zeros || lit > end - pos) return Names[k] + ": bad run";
                    at += zeros;
                    Buffer.BlockCopy(d, pos, p, at, lit);
                    pos += lit;
                    at += lit;
                    count += lit;
                }
                if (at != n) return Names[k] + ": covers " + at + " cells, not " + n;
                if (count != want) return Names[k] + ": " + count + " painted cells, the header says " + want;
                counts[k] = count;
                planes[k] = p;
            }
            if (pos != d.Length) return (d.Length - pos) + " bytes left over";
            return null;
        }

        // Writes the planes into the grid (a surface with no plane becomes zero), marking each
        // 120-cell block that changed or has paint. Returns the number of cells that changed.
        static int Apply(TerrainManager.SurfaceCell[] raw, byte[][] planes, bool[] dirty)
        {
            int changed = 0;
            for (int i = 0; i < raw.Length; i++)
            {
                TerrainManager.SurfaceCell c = new TerrainManager.SurfaceCell();
                if (planes[0] != null) c.m_clipped = planes[0][i];
                if (planes[1] != null) c.m_ruined = planes[1][i];
                if (planes[2] != null) c.m_gravel = planes[2][i];
                if (planes[3] != null) c.m_field = planes[3][i];
                if (planes[4] != null) c.m_pavementA = planes[4][i];
                if (planes[5] != null) c.m_pavementB = planes[5][i];
                TerrainManager.SurfaceCell o = raw[i];
                bool differs = o.m_clipped != c.m_clipped || o.m_ruined != c.m_ruined || o.m_gravel != c.m_gravel ||
                               o.m_field != c.m_field || o.m_pavementA != c.m_pavementA || o.m_pavementB != c.m_pavementB;
                bool painted = (c.m_clipped | c.m_ruined | c.m_gravel | c.m_field | c.m_pavementA | c.m_pavementB) != 0;
                if (differs) { raw[i] = c; changed++; }
                if (differs || painted)
                {
                    int x = i % Res, z = i / Res;
                    dirty[Math.Min(z / Block, 8) * 9 + Math.Min(x / Block, 8)] = true;
                }
            }
            return changed;
        }

        // Redraws the ground's surface over each marked block. UpdateArea keeps at most 128 cells a
        // side, so one block plus a cell either side (122) at a time.
        static int Redraw(bool[] dirty)
        {
            int n = 0;
            for (int k = 0; k < 81; k++)
            {
                if (!dirty[k]) continue;
                int bi = k % 9, bj = k / 9;
                TerrainModify.UpdateArea(bi * Block - 1, bj * Block - 1, bi * Block + Block, bj * Block + Block, false, true, false);
                n++;
            }
            return n;
        }

        // ---- helpers ----

        // only modes that read a map or city file; "new map" and the asset and theme editors keep
        // whatever the dictionary held before
        static bool Applies()
        {
            SimulationMetaData meta = Singleton<SimulationManager>.instance.m_metaData;
            if (meta == null) return false;
            switch (meta.m_updateMode)
            {
                case SimulationManager.UpdateMode.LoadMap:
                case SimulationManager.UpdateMode.NewGameFromMap:
                case SimulationManager.UpdateMode.LoadGame:
                case SimulationManager.UpdateMode.NewScenarioFromGame:
                case SimulationManager.UpdateMode.NewScenarioFromMap:
                case SimulationManager.UpdateMode.LoadScenario:
                case SimulationManager.UpdateMode.NewGameFromScenario:
                case SimulationManager.UpdateMode.UpdateScenarioFromGame:
                case SimulationManager.UpdateMode.UpdateScenarioFromMap:
                    return true;
                default:
                    return false;
            }
        }

        static string ModeName()
        {
            try
            {
                SimulationMetaData meta = Singleton<SimulationManager>.instance.m_metaData;
                return meta == null ? "unknown" : meta.m_updateMode.ToString();
            }
            catch (Exception) { return "unknown"; }
        }

        static string CountsJson(int[] counts)
        {
            StringBuilder b = new StringBuilder("{");
            for (int k = 0; k < 6; k++) b.Append(k > 0 ? "," : "").Append(Bridge.Quote(Names[k])).Append(":").Append(counts[k]);
            return b.Append("}").ToString();
        }

        static long Ms(DateTime t0) { return (long)(DateTime.Now - t0).TotalMilliseconds; }

        // Has the handlers library register its PtSurfaceLayer, which carries RawSurface into the
        // city's bought tiles. Uses the newest copy already loaded, or loads the newest one from
        // WellingtonBridge\handlers as the pump does. Returns JSON: the handlers' answer, or why not.
        static string RegisterLayer()
        {
            try
            {
                MethodInfo m = null;
                foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
                {
                    Type t;
                    try { t = a.GetType("WellingtonHandlers.Handlers"); }
                    catch (Exception) { continue; }
                    if (t == null) continue;
                    MethodInfo f = t.GetMethod("PsLayerForLoad", BindingFlags.Public | BindingFlags.Static);
                    if (f != null) m = f;      // the last loaded wins
                }
                if (m == null && Directory.Exists(Bridge.HandlerDir))
                {
                    string newest = null;
                    DateTime newestTime = DateTime.MinValue;
                    foreach (string f in Directory.GetFiles(Bridge.HandlerDir, "*.dll"))
                    {
                        DateTime t = File.GetLastWriteTimeUtc(f);
                        if (t > newestTime) { newest = f; newestTime = t; }
                    }
                    if (newest != null)
                    {
                        Type t = Assembly.Load(File.ReadAllBytes(newest)).GetType("WellingtonHandlers.Handlers");
                        if (t != null) m = t.GetMethod("PsLayerForLoad", BindingFlags.Public | BindingFlags.Static);
                    }
                }
                if (m == null) return "{\"registered\":false,\"why\":\"no handlers library with PsLayerForLoad; run game.py surfacelayer\"}";
                return (string)m.Invoke(null, null);
            }
            catch (Exception e)
            {
                Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                return "{\"registered\":false,\"why\":" + Bridge.Quote(inner.ToString()) + "}";
            }
        }
    }
}
