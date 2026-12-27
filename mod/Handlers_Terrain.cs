// Terrain commands: read and change the game's terrain heights directly, as the editor's
// terrain brushes do, without re-importing a heightmap.
//
//   terrainget                data lines "i j": the raw height at each cell of the 1081 x 1081 grid
//                             (16 m cells; i runs east, j runs north, cell 540,540 is the centre).
//                             Heights are raw units: metres x 64.
//   terrainset [raise|exact]  data lines "i j value": sets each cell to value (raw units). With
//                             raise, the default, a cell only ever goes up. Replies with how many
//                             cells changed. The terrain, water and anything built on it update
//                             as they do after a brush stroke.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.Collections.Generic;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const int TrRes = 1081;

        static List<int[]> TrCells(string[] lines, int width)
        {
            List<int[]> cells = new List<int[]>();
            for (int li = 1; li < lines.Length; li++)
            {
                string[] p = lines[li].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                if (p.Length < width) continue;
                int[] c = new int[width];
                for (int k = 0; k < width; k++) c[k] = int.Parse(p[k], System.Globalization.CultureInfo.InvariantCulture);
                if (c[0] < 0 || c[0] >= TrRes || c[1] < 0 || c[1] >= TrRes) continue;
                cells.Add(c);
            }
            return cells;
        }

        // Hand the raw heights back to the game through SetRawHeightMap, the editor's own import:
        // only that rebuilds the ground the game shows (FinalHeights). Writing RawHeights and
        // calling TerrainModify.UpdateArea changes the numbers but leaves the shown ground as it
        // was, which is how roads ended up in trenches cut into the old land on 5 December.
        static void TrReload()
        {
            ushort[] raw = TerrainManager.instance.RawHeights;
            byte[] map = new byte[TrRes * TrRes * 2];
            for (int r = 0; r < TrRes; r++)          // SetRawHeightMap takes the north row first
                for (int i = 0; i < TrRes; i++)
                {
                    ushort v = raw[(TrRes - 1 - r) * TrRes + i];
                    int at = 2 * (r * TrRes + i);
                    map[at] = (byte)(v & 255); map[at + 1] = (byte)(v >> 8);
                }
            TerrainManager.instance.SetRawHeightMap(map);
        }

        public static void Cmd_terrainget(string[] args, string[] lines, string outPath)
        {
            try
            {
                List<int[]> cells = TrCells(lines, 2);
                // "final": the heights after roads and buildings have shaped them; "backup": the
                // editor's undo copy; default the raw heights
                string which = args.Length > 0 ? args[0] : "raw";
                ushort[] raw = which == "final" ? TerrainManager.instance.FinalHeights
                             : which == "backup" ? TerrainManager.instance.BackupHeights
                             : which == "raw2" ? TerrainManager.instance.RawHeights2
                             : TerrainManager.instance.RawHeights;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"heights\":[");
                for (int n = 0; n < cells.Count; n++)
                    b.Append(n > 0 ? "," : "").Append(raw[cells[n][1] * TrRes + cells[n][0]]);
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // terrainimport (new.raw and old.raw on data lines, then optionally "force"): like
        // importing new.raw as the heightmap, but each cell changes only where the game still
        // has old.raw's value there, so edits made in the editor since old.raw was loaded are
        // kept. With force every cell takes new.raw's value. Both files are 1081 x 1081 little-endian
        // 16-bit values, south row first (the game's own order).
        public static void Cmd_terrainimport(string[] args, string[] lines, string outPath)
        {
            // the two paths come as data lines, since paths may hold spaces
            if (lines.Length < 3) { Answer(outPath, Fail("terrainimport, then new.raw and old.raw on lines of their own")); return; }
            byte[] nw, old;
            try { nw = System.IO.File.ReadAllBytes(lines[1].Trim()); old = System.IO.File.ReadAllBytes(lines[2].Trim()); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            // a third data line "force" replaces every cell, edited or not
            bool force = lines.Length > 3 && lines[3].Trim() == "force";
            if (nw.Length != TrRes * TrRes * 2 || old.Length != TrRes * TrRes * 2)
            { Answer(outPath, Fail("files must be " + (TrRes * TrRes * 2) + " bytes")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ushort[] raw = TerrainManager.instance.RawHeights;
                    ushort[] raw2 = TerrainManager.instance.RawHeights2;
                    int changed = 0, kept = 0;
                    for (int at = 0; at < TrRes * TrRes; at++)
                    {
                        ushort n = (ushort)(nw[2 * at] | (nw[2 * at + 1] << 8));
                        ushort o = (ushort)(old[2 * at] | (old[2 * at + 1] << 8));
                        if (n == raw[at] && n == raw2[at]) continue;
                        if (raw[at] != o && !force) { kept++; continue; }
                        raw[at] = n; raw2[at] = n;
                        changed++;
                    }
                    if (changed > 0) TrReload();
                    Answer(outPath, "{\"ok\":true,\"changed\":" + changed + ",\"kept_edited\":" + kept + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // terrainrefresh: rebuild the ground the game shows from the raw heights (see TrReload).
        // Replies with how many cells of the second raw copy (RawHeights2) were out of step.
        public static void Cmd_terrainrefresh(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ushort[] raw = TerrainManager.instance.RawHeights;
                    ushort[] raw2 = TerrainManager.instance.RawHeights2;
                    int synced = 0;
                    for (int at = 0; at < TrRes * TrRes; at++)
                        if (raw2[at] != raw[at]) { raw2[at] = raw[at]; synced++; }
                    TrReload();
                    Answer(outPath, "{\"ok\":true,\"synced\":" + synced + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // terrainload (a .raw path on a data line, then optionally "flip"): load a heightmap the
        // way the editor's import does, through TerrainManager.SetRawHeightMap, which sets every
        // copy of the heights and rebuilds the ground the game shows. The file is 1081 x 1081
        // little-endian 16-bit values, south row first; with flip the rows are reversed first.
        public static void Cmd_terrainload(string[] args, string[] lines, string outPath)
        {
            if (lines.Length < 2) { Answer(outPath, Fail("terrainload, then the .raw path on a line of its own")); return; }
            byte[] map;
            try { map = System.IO.File.ReadAllBytes(lines[1].Trim()); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            if (map.Length != TrRes * TrRes * 2) { Answer(outPath, Fail("file must be " + (TrRes * TrRes * 2) + " bytes")); return; }
            if (lines.Length > 2 && lines[2].Trim() == "flip")
            {
                byte[] f = new byte[map.Length];
                int row = TrRes * 2;
                for (int r = 0; r < TrRes; r++) Array.Copy(map, r * row, f, (TrRes - 1 - r) * row, row);
                map = f;
            }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    TerrainManager.instance.SetRawHeightMap(map);
                    Answer(outPath, "{\"ok\":true}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_terrainset(string[] args, string[] lines, string outPath)
        {
            bool exact = args.Length > 0 && args[0] == "exact";
            List<int[]> cells;
            try { cells = TrCells(lines, 3); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ushort[] raw = TerrainManager.instance.RawHeights;
                    ushort[] raw2 = TerrainManager.instance.RawHeights2;
                    int changed = 0, minI = TrRes, minJ = TrRes, maxI = -1, maxJ = -1;
                    foreach (int[] c in cells)
                    {
                        int at = c[1] * TrRes + c[0];
                        int v = Mathf.Clamp(c[2], 0, 65535);
                        if ((v == raw[at] && v == raw2[at]) || (!exact && v < raw[at])) continue;
                        raw[at] = (ushort)v; raw2[at] = (ushort)v;
                        changed++;
                        minI = Math.Min(minI, c[0]); maxI = Math.Max(maxI, c[0]);
                        minJ = Math.Min(minJ, c[1]); maxJ = Math.Max(maxJ, c[1]);
                    }
                    if (changed > 0) TrReload();
                    Answer(outPath, "{\"ok\":true,\"changed\":" + changed + ",\"cells\":" + cells.Count +
                           ",\"box\":[" + minI + "," + minJ + "," + maxI + "," + maxJ + "]}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
