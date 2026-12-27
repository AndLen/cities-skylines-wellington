// Paint commands: natural resources and the ground's surface, set cell by cell from lists the
// scripts make (scripts/make_paint.py writes them, scripts/game.py paint sends them).
//
// Natural resources live in NaturalResourceManager.m_naturalResources, a 512 x 512 grid of
// 33.75 m cells covering the whole 17.28 km map. Cell i, j has its south-west corner at
// x = (i - 256) x 33.75, z = (j - 256) x 33.75: i runs east and j runs north, and the array index
// is j x 512 + i. Each cell holds a byte (0 to 255) of ore, oil, sand, fertility and forest, among
// others. These are saved with the map and colour the ground in the editor and the game: ore
// reddish rock, oil dark, sand pale, fertility green-brown and forest dark green.
//
// The editor's resource brush (ResourceTool.ApplyBrush) works on the same grid and keeps two
// pairs apart: painting ore eats oil first and the other way round, and painting sand eats
// fertility and the other way round. It will not paint fertility on a cell with forest. It then
// calls NaturalResourceManager.AreaModified, which redraws the resource texture. The commands
// here follow the same rules. Forest has no brush: the game works it out from the trees in each
// cell (NaturalResourceManager.TreesModified, 15 per tree up to 255, also clearing fertility),
// every time a tree in that cell is planted or removed. So a forest value set here holds only
// until a tree in that cell changes, and forestfromtrees puts every cell back to what its trees
// say.
//
// The ground's surface is TerrainManager.RawSurface, a 1080 x 1080 grid of 16 m cells. Cell i, j
// sits at x = (i - 540) x 16, z = (j - 540) x 16 (the same points as the heightmap's pixels,
// with the heightmap's north row being j = 1080, which the surface grid leaves out), and the
// index is j x 1080 + i. Each cell has bytes for clipped, ruined, gravel, field, pavementA and
// pavementB, blended over the grass. Nothing in the base game writes this grid (the asset
// editor's surface tool paints a building's own cells instead), and the game does NOT save it:
// TerrainManager's saved data is the heights alone. The bridge mod saves it itself
// (mod/Bridge_PaintSave.cs; game.py paintsaved reports on it).
//
// How painted surface gets onto the screen (from TerrainModify, TerrainPatch and TerrainManager
// in the decompiled game):
//  - The ground is drawn in 81 patches of 120 x 120 cells, each with its own surface textures.
//    TerrainPatch.Refresh runs for every patch every frame and rewrites the texture only over
//    the patch's m_surfaceModified area, which TerrainModify.UpdateArea(..., surface: true) fills.
//  - UpdateArea clips its area to 128 cells a side (the size of m_tempSurface), keeping the
//    south-west corner. The first version of surfaceset passed the box around a whole batch,
//    which spans the map, so only a 2 km corner was redrawn: that is why gravel "didn't show".
//    PtRedraw now calls UpdateArea once per 120-cell block that changed.
//  - A patch that is a plain patch (unbought land in a city, and everything in the Map Editor)
//    draws RawSurface directly, so the paint shows there once the patch is redrawn.
//  - A detailed patch (a tile the city has bought) draws m_detailSurface instead, on a 4 m grid,
//    and never reads RawSurface. Every UpdateArea clears that grid over its area and asks the
//    managers (buildings, roads, props, trees) to paint into it again. So raw surface paint
//    never shows in bought tiles on its own. PtSurfaceLayer is a terrain manager registered with
//    TerrainManager.RegisterTerrainManager that paints RawSurface into that grid too (each
//    surface the larger of the two, clipped left alone), so the paint shows in bought tiles and
//    stays when a road or building there redraws the ground. surfaceset registers it.
//
// What lasts:
//  - Resources: saved with the map and the city (NaturalResourceManager's data), so they last.
//  - Surfaces: the game never saves them, so the bridge mod does (mod/Bridge_PaintSave.cs): it
//    keeps the painted cells in the saved map or city through ICities' SerializableDataExtension
//    and, while the map or city loads, writes them back into RawSurface, registers the layer
//    (PsLayerForLoad in Handlers_PaintSave.cs) and redraws the ground. That needs the bridge
//    built from 6 December 2026 on, and a game restart to load it. Without it the paint is gone
//    after a restart and has to be sent again (game.py paint --keep with the surface files).
//    RawSurface is only ever allocated once, when the game starts, and no code clears it, so
//    paint stays in memory when a map saved without paint is loaded in the same run, and would
//    then be saved into that map too. The layer is a registration in the running game and also
//    goes at a restart; surfaceset and a load with saved paint put it back.
//
//   resourceset <ore|oil|sand|fertility|forest> [max]
//            data lines "i j value" (value 0 to 255) on the 512 grid. Sets the resource in each
//            cell, or with max only ever raises it. A non-zero value clears the paired resource
//            in that cell, as the brush does (ore and oil, sand and fertility, forest clears
//            fertility); fertility is refused on cells with forest. Replies with how many cells
//            changed, how many had their pair cleared and how many were refused.
//   resourceget [names]
//            with data lines "i j": each named resource (default all five) at each cell, as
//            lists in the order given. Without data lines: for each resource, the number of
//            cells above zero and the sum over the map.
//   resourceclear [names]
//            sets the named resources (default ore, oil, sand and fertility) to zero over the
//            whole map. Forest is only cleared when named, since the trees own it.
//   forestfromtrees
//            works out every cell's forest again from the trees standing in it, as the game
//            does when a tree changes.
//   surfaceset <ruined|gravel|field|pavementA|pavementB|clipped> [max]
//            data lines "i j value" (value 0 to 255) on the 1080 grid. Sets that surface
//            in each cell, or with max only ever raises it, makes sure the layer for bought
//            tiles is registered, and redraws the ground there. Saved with the map by the
//            bridge; see above. Replies with the number of 120-cell blocks redrawn.
//   surfaceget [names]
//            like resourceget, for the surface grid (default all six).
//   surfaceclear [names]
//            sets the named surfaces (default all six) to zero over the whole map and redraws
//            the ground.
//   surfacelayer [on|off|status]
//            registers (on, the default) or removes (off) the layer that carries the painted
//            surface into bought tiles, then redraws the whole map; status only reports. Any
//            copy left by an older handlers library is replaced, so there is only ever one.
//   surfaceredraw
//            redraws the ground's surface over the whole map, in 81 blocks.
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
        const int PtRes = 512;             // NaturalResourceManager.RESOURCEGRID_RESOLUTION
        const float PtCell = 33.75f;       // NaturalResourceManager.RESOURCEGRID_CELL_SIZE
        const int PtSurf = 1080;           // TerrainManager.RAW_RESOLUTION
        const float PtSurfCell = 16f;      // TerrainManager.RAW_CELL_SIZE

        static readonly string[] PtResources = { "ore", "oil", "sand", "fertility", "forest" };
        static readonly string[] PtSurfaces = { "clipped", "ruined", "gravel", "field", "pavementA", "pavementB" };

        // "i j" or "i j value" data lines, dropping cells outside the grid; value is clamped to a byte
        static List<int[]> PtCells(string[] lines, int res, int width)
        {
            List<int[]> cells = new List<int[]>();
            for (int li = 1; li < lines.Length; li++)
            {
                string[] p = lines[li].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                if (p.Length < width) continue;
                int[] c = new int[width];
                for (int k = 0; k < width; k++) c[k] = int.Parse(p[k], System.Globalization.CultureInfo.InvariantCulture);
                if (c[0] < 0 || c[0] >= res || c[1] < 0 || c[1] >= res) continue;
                if (width > 2) c[2] = Mathf.Clamp(c[2], 0, 255);
                cells.Add(c);
            }
            return cells;
        }

        static string[] PtNames(string[] args, int from, string[] all, string[] fallback, out string bad)
        {
            bad = null;
            if (args.Length <= from) return fallback;
            List<string> names = new List<string>();
            for (int k = from; k < args.Length; k++)
            {
                string n = PtMatch(args[k], all);
                if (n == null) { bad = args[k]; return null; }
                names.Add(n);
            }
            return names.ToArray();
        }

        // the canonical spelling of a name, matched without regard to case; "fertile" is fertility
        static string PtMatch(string name, string[] all)
        {
            if (name.ToLower() == "fertile") name = "fertility";
            foreach (string a in all) if (a.ToLower() == name.ToLower()) return a;
            return null;
        }

        static byte PtGetRes(ref NaturalResourceManager.ResourceCell r, string what)
        {
            switch (what)
            {
                case "ore": return r.m_ore;
                case "oil": return r.m_oil;
                case "sand": return r.m_sand;
                case "fertility": return r.m_fertility;
                default: return r.m_forest;
            }
        }

        static void PtSetRes(ref NaturalResourceManager.ResourceCell r, string what, byte v)
        {
            switch (what)
            {
                case "ore": r.m_ore = v; break;
                case "oil": r.m_oil = v; break;
                case "sand": r.m_sand = v; break;
                case "fertility": r.m_fertility = v; break;
                default: r.m_forest = v; break;
            }
        }

        static byte PtGetSurf(ref TerrainManager.SurfaceCell s, string what)
        {
            switch (what)
            {
                case "clipped": return s.m_clipped;
                case "ruined": return s.m_ruined;
                case "gravel": return s.m_gravel;
                case "field": return s.m_field;
                case "pavementA": return s.m_pavementA;
                default: return s.m_pavementB;
            }
        }

        static void PtSetSurf(ref TerrainManager.SurfaceCell s, string what, byte v)
        {
            switch (what)
            {
                case "clipped": s.m_clipped = v; break;
                case "ruined": s.m_ruined = v; break;
                case "gravel": s.m_gravel = v; break;
                case "field": s.m_field = v; break;
                case "pavementA": s.m_pavementA = v; break;
                default: s.m_pavementB = v; break;
            }
        }

        // the resource the brush keeps apart from this one, or null
        static string PtPair(string what)
        {
            switch (what)
            {
                case "ore": return "oil";
                case "oil": return "ore";
                case "sand": return "fertility";
                case "fertility": return "sand";
                case "forest": return "fertility";
                default: return null;
            }
        }

        const int PtBlock = 120;           // cells a side of one terrain patch (TerrainPatch)

        // the box of changed surface cells in each of the 81 terrain patches
        class PtBlocks
        {
            public readonly int[] MinI = new int[81], MinJ = new int[81], MaxI = new int[81], MaxJ = new int[81];
            public PtBlocks() { for (int k = 0; k < 81; k++) { MinI[k] = MinJ[k] = int.MaxValue; MaxI[k] = MaxJ[k] = -1; } }
            public void Add(int i, int j)
            {
                int k = Math.Min(j / PtBlock, 8) * 9 + Math.Min(i / PtBlock, 8);
                MinI[k] = Math.Min(MinI[k], i); MaxI[k] = Math.Max(MaxI[k], i);
                MinJ[k] = Math.Min(MinJ[k], j); MaxJ[k] = Math.Max(MaxJ[k], j);
            }
            public void All()
            {
                for (int bj = 0; bj < 9; bj++)
                    for (int bi = 0; bi < 9; bi++)
                    {
                        Add(bi * PtBlock, bj * PtBlock);
                        Add(Math.Min(bi * PtBlock + PtBlock - 1, PtSurf - 1), Math.Min(bj * PtBlock + PtBlock - 1, PtSurf - 1));
                    }
            }
        }

        // Redraw the ground's surface over the changed cells, one patch at a time. UpdateArea keeps
        // at most 128 cells a side of what it is given (its m_tempSurface is 513 x 513 on the 4 m
        // grid), so a box around cells all over the map would redraw only its south-west corner;
        // a patch's box plus one cell either side is 122 cells at most. Each call also has the
        // roads, buildings, props, trees and PtSurfaceLayer paint bought tiles there again.
        // Returns the number of blocks redrawn. Runs on the simulation thread.
        static int PtRedraw(PtBlocks b)
        {
            int n = 0;
            for (int k = 0; k < 81; k++)
            {
                if (b.MaxI[k] < 0) continue;
                TerrainModify.UpdateArea(b.MinI[k] - 1, b.MinJ[k] - 1, b.MaxI[k] + 1, b.MaxJ[k] + 1, false, true, false);
                n++;
            }
            return n;
        }

        static FastList<ITerrainManager> PtManagers()
        {
            System.Reflection.FieldInfo f = typeof(TerrainManager).GetField("m_managers",
                System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Static);
            return f == null ? null : f.GetValue(null) as FastList<ITerrainManager>;
        }

        // how many copies of the layer are registered, and whether one is from this library
        static int PtLayerCount(FastList<ITerrainManager> list, out bool current)
        {
            int n = 0;
            current = false;
            for (int k = 0; k < list.m_size; k++)
            {
                ITerrainManager t = list.m_buffer[k];
                if (t == null || t.GetType().Name != "PtSurfaceLayer") continue;
                n++;
                if (t.GetType() == typeof(PtSurfaceLayer)) current = true;
            }
            return n;
        }

        // register the layer (on) or take it away (off), leaving exactly one copy from this library
        // when on. Returns true when anything changed. Runs on the simulation thread, which is the
        // one that walks the list.
        static bool PtSetLayer(bool on)
        {
            FastList<ITerrainManager> list = PtManagers();
            if (list == null) throw new Exception("TerrainManager.m_managers not found");
            bool current;
            int n = PtLayerCount(list, out current);
            if (on && n == 1 && current) return false;
            if (!on && n == 0) return false;
            for (int k = list.m_size - 1; k >= 0; k--)
            {
                ITerrainManager t = list.m_buffer[k];
                if (t != null && t.GetType().Name == "PtSurfaceLayer") list.RemoveAt(k);
            }
            if (on) TerrainManager.RegisterTerrainManager(new PtSurfaceLayer());
            return true;
        }

        static string PtLayerJson()
        {
            FastList<ITerrainManager> list = PtManagers();
            if (list == null) return "\"layer\":\"unknown\"";
            bool current;
            int n = PtLayerCount(list, out current);
            int detailed = 0;
            foreach (TerrainPatch p in TerrainManager.instance.m_patches) if (p.m_simDetailIndex != 0) detailed++;
            return "\"layer\":" + (n > 0 ? "true" : "false") + ",\"layerCopies\":" + n + ",\"layerCurrent\":" + (current ? "true" : "false") +
                   ",\"detailedPatches\":" + detailed;
        }

        // Paint RawSurface into the 4 m surface grid of bought tiles over the area being redrawn.
        // Called by PtSurfaceLayer from TerrainModify's update, after the grid there has been
        // cleared and while the roads and buildings paint into it; the game then copies it into
        // m_detailSurface. m_tempSurface covers the area's box on the 4 m grid, row by row from
        // its south-west corner, as TerrainModify lays it out.
        internal static void PtPaintDetail(TerrainArea area)
        {
            TerrainManager tm = TerrainManager.instance;
            if (!tm.m_modifyingSurface || area.m_minX > area.m_maxX || area.m_minZ > area.m_maxZ) return;
            TerrainManager.SurfaceCell[] temp = tm.m_tempSurface, raw = tm.RawSurface;
            int ax = area.m_minX << 2, az = area.m_minZ << 2, bx = area.m_maxX << 2, bz = area.m_maxZ << 2;
            int width = ((area.m_maxX - area.m_minX) << 2) + 1;
            for (int pz = 0; pz < 9; pz++)
                for (int px = 0; px < 9; px++)
                {
                    if (tm.m_patches[pz * 9 + px].m_simDetailIndex == 0) continue;
                    int x0 = Math.Max(ax, px * 480), x1 = Math.Min(bx, px * 480 + 479);
                    int z0 = Math.Max(az, pz * 480), z1 = Math.Min(bz, pz * 480 + 479);
                    for (int z = z0; z <= z1; z++)
                    {
                        int rz = Math.Min(z >> 2, PtSurf - 1);
                        int r0 = rz * PtSurf, r1 = Math.Min(rz + 1, PtSurf - 1) * PtSurf;
                        int fz = z & 3;
                        int row = (z - az) * width - ax;
                        for (int x = x0; x <= x1; x++)
                        {
                            int rx = Math.Min(x >> 2, PtSurf - 1), rx1 = Math.Min(rx + 1, PtSurf - 1);
                            int fx = x & 3;
                            TerrainManager.SurfaceCell a = raw[r0 + rx], b = raw[r0 + rx1], c = raw[r1 + rx], d = raw[r1 + rx1];
                            if (PtPainted(ref a) + PtPainted(ref b) + PtPainted(ref c) + PtPainted(ref d) == 0) continue;
                            int at = row + x;
                            if (at < 0 || at >= temp.Length) continue;
                            TerrainManager.SurfaceCell t = temp[at];
                            t.m_ruined = PtMaxLerp(t.m_ruined, a.m_ruined, b.m_ruined, c.m_ruined, d.m_ruined, fx, fz);
                            t.m_gravel = PtMaxLerp(t.m_gravel, a.m_gravel, b.m_gravel, c.m_gravel, d.m_gravel, fx, fz);
                            t.m_field = PtMaxLerp(t.m_field, a.m_field, b.m_field, c.m_field, d.m_field, fx, fz);
                            t.m_pavementA = PtMaxLerp(t.m_pavementA, a.m_pavementA, b.m_pavementA, c.m_pavementA, d.m_pavementA, fx, fz);
                            t.m_pavementB = PtMaxLerp(t.m_pavementB, a.m_pavementB, b.m_pavementB, c.m_pavementB, d.m_pavementB, fx, fz);
                            temp[at] = t;
                        }
                    }
                }
        }

        // the painted surfaces of a cell added up (clipped is left out: it cuts holes in the ground)
        static int PtPainted(ref TerrainManager.SurfaceCell s)
        {
            return s.m_ruined + s.m_gravel + s.m_field + s.m_pavementA + s.m_pavementB;
        }

        // the larger of have and the bilinear blend of four corners, with fx and fz in quarters
        static byte PtMaxLerp(byte have, byte a, byte b, byte c, byte d, int fx, int fz)
        {
            int south = a * (4 - fx) + b * fx, north = c * (4 - fx) + d * fx;
            int v = (south * (4 - fz) + north * fz + 8) >> 4;
            return (byte)Math.Max((int)have, Math.Min(v, 255));
        }

        public static void Cmd_resourceset(string[] args, string[] lines, string outPath)
        {
            string what = args.Length > 0 ? PtMatch(args[0], PtResources) : null;
            if (what == null) { Answer(outPath, Fail("resourceset ore|oil|sand|fertility|forest [max], then lines \"i j value\"")); return; }
            bool max = args.Length > 1 && args[1] == "max";
            List<int[]> cells;
            try { cells = PtCells(lines, PtRes, 3); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NaturalResourceManager.ResourceCell[] res = NaturalResourceManager.instance.m_naturalResources;
                    string pair = PtPair(what);
                    int changed = 0, paired = 0, refused = 0;
                    int minI = PtRes, minJ = PtRes, maxI = -1, maxJ = -1;
                    foreach (int[] c in cells)
                    {
                        int at = c[1] * PtRes + c[0];
                        NaturalResourceManager.ResourceCell r = res[at];
                        byte old = PtGetRes(ref r, what);
                        byte v = (byte)(max ? Math.Max((int)old, c[2]) : c[2]);
                        if (what == "fertility" && v > 0 && r.m_forest > 0) { refused++; continue; }
                        bool touched = v != old;
                        PtSetRes(ref r, what, v);
                        if (v > 0 && pair != null && PtGetRes(ref r, pair) > 0) { PtSetRes(ref r, pair, 0); paired++; touched = true; }
                        if (!touched) continue;
                        res[at] = r;
                        changed++;
                        minI = Math.Min(minI, c[0]); maxI = Math.Max(maxI, c[0]);
                        minJ = Math.Min(minJ, c[1]); maxJ = Math.Max(maxJ, c[1]);
                    }
                    if (changed > 0) NaturalResourceManager.instance.AreaModified(minI, minJ, maxI, maxJ);
                    Answer(outPath, "{\"ok\":true,\"resource\":" + Q(what) + ",\"cells\":" + cells.Count + ",\"changed\":" + changed +
                           ",\"pairCleared\":" + paired + ",\"refused\":" + refused +
                           ",\"box\":[" + minI + "," + minJ + "," + maxI + "," + maxJ + "]}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_resourceget(string[] args, string[] lines, string outPath)
        {
            try
            {
                string bad;
                string[] names = PtNames(args, 0, PtResources, PtResources, out bad);
                if (names == null) { Answer(outPath, Fail("no resource called " + bad)); return; }
                NaturalResourceManager.ResourceCell[] res = NaturalResourceManager.instance.m_naturalResources;
                List<int[]> cells = PtCells(lines, PtRes, 2);
                StringBuilder b = new StringBuilder("{\"ok\":true");
                foreach (string n in names)
                {
                    b.Append(",").Append(Q(n)).Append(":");
                    if (lines.Length > 1)
                    {
                        b.Append("[");
                        for (int k = 0; k < cells.Count; k++)
                        {
                            NaturalResourceManager.ResourceCell r = res[cells[k][1] * PtRes + cells[k][0]];
                            b.Append(k > 0 ? "," : "").Append(PtGetRes(ref r, n));
                        }
                        b.Append("]");
                    }
                    else
                    {
                        int count = 0; long sum = 0;
                        for (int at = 0; at < res.Length; at++)
                        {
                            byte v = PtGetRes(ref res[at], n);
                            if (v > 0) { count++; sum += v; }
                        }
                        b.Append("{\"cells\":").Append(count).Append(",\"sum\":").Append(sum).Append("}");
                    }
                }
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        public static void Cmd_resourceclear(string[] args, string[] lines, string outPath)
        {
            string bad;
            string[] names = PtNames(args, 0, PtResources, new string[] { "ore", "oil", "sand", "fertility" }, out bad);
            if (names == null) { Answer(outPath, Fail("no resource called " + bad)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NaturalResourceManager.ResourceCell[] res = NaturalResourceManager.instance.m_naturalResources;
                    int changed = 0;
                    for (int at = 0; at < res.Length; at++)
                    {
                        bool touched = false;
                        foreach (string n in names)
                            if (PtGetRes(ref res[at], n) != 0) { PtSetRes(ref res[at], n, 0); touched = true; }
                        if (touched) changed++;
                    }
                    if (changed > 0) NaturalResourceManager.instance.AreaModified(0, 0, PtRes - 1, PtRes - 1);
                    Answer(outPath, "{\"ok\":true,\"cleared\":" + Q(string.Join(" ", names)) + ",\"changed\":" + changed + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_forestfromtrees(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NaturalResourceManager nrm = NaturalResourceManager.instance;
                    NaturalResourceManager.ResourceCell[] res = nrm.m_naturalResources;
                    int changed = 0, forested = 0;
                    for (int j = 0; j < PtRes; j++)
                        for (int i = 0; i < PtRes; i++)
                        {
                            byte before = res[j * PtRes + i].m_forest;
                            nrm.TreesModified(new Vector3((i - PtRes / 2 + 0.5f) * PtCell, 0f, (j - PtRes / 2 + 0.5f) * PtCell));
                            byte after = res[j * PtRes + i].m_forest;
                            if (after != before) changed++;
                            if (after > 0) forested++;
                        }
                    Answer(outPath, "{\"ok\":true,\"changed\":" + changed + ",\"forestCells\":" + forested + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_surfaceset(string[] args, string[] lines, string outPath)
        {
            string what = args.Length > 0 ? PtMatch(args[0], PtSurfaces) : null;
            if (what == null) { Answer(outPath, Fail("surfaceset ruined|gravel|field|pavementA|pavementB|clipped [max], then lines \"i j value\"")); return; }
            bool max = args.Length > 1 && args[1] == "max";
            List<int[]> cells;
            try { cells = PtCells(lines, PtSurf, 3); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    TerrainManager.SurfaceCell[] surf = TerrainManager.instance.RawSurface;
                    int changed = 0, minI = PtSurf, minJ = PtSurf, maxI = -1, maxJ = -1;
                    PtBlocks blocks = new PtBlocks();
                    foreach (int[] c in cells)
                    {
                        int at = c[1] * PtSurf + c[0];
                        byte old = PtGetSurf(ref surf[at], what);
                        byte v = (byte)(max ? Math.Max((int)old, c[2]) : c[2]);
                        if (v == old) continue;
                        PtSetSurf(ref surf[at], what, v);
                        changed++;
                        blocks.Add(c[0], c[1]);
                        minI = Math.Min(minI, c[0]); maxI = Math.Max(maxI, c[0]);
                        minJ = Math.Min(minJ, c[1]); maxJ = Math.Max(maxJ, c[1]);
                    }
                    // with the layer newly registered, bought tiles painted earlier need a redraw too
                    bool layerNew = PtSetLayer(true);
                    if (layerNew) blocks.All();
                    int redrawn = PtRedraw(blocks);
                    Answer(outPath, "{\"ok\":true,\"surface\":" + Q(what) + ",\"cells\":" + cells.Count + ",\"changed\":" + changed +
                           ",\"box\":[" + minI + "," + minJ + "," + maxI + "," + maxJ + "],\"blocksRedrawn\":" + redrawn +
                           ",\"layerRegistered\":" + (layerNew ? "true" : "false") + "," + PtLayerJson() + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_surfaceget(string[] args, string[] lines, string outPath)
        {
            try
            {
                string bad;
                string[] names = PtNames(args, 0, PtSurfaces, PtSurfaces, out bad);
                if (names == null) { Answer(outPath, Fail("no surface called " + bad)); return; }
                TerrainManager.SurfaceCell[] surf = TerrainManager.instance.RawSurface;
                List<int[]> cells = PtCells(lines, PtSurf, 2);
                StringBuilder b = new StringBuilder("{\"ok\":true");
                foreach (string n in names)
                {
                    b.Append(",").Append(Q(n)).Append(":");
                    if (lines.Length > 1)
                    {
                        b.Append("[");
                        for (int k = 0; k < cells.Count; k++)
                            b.Append(k > 0 ? "," : "").Append(PtGetSurf(ref surf[cells[k][1] * PtSurf + cells[k][0]], n));
                        b.Append("]");
                    }
                    else
                    {
                        int count = 0; long sum = 0;
                        for (int at = 0; at < surf.Length; at++)
                        {
                            byte v = PtGetSurf(ref surf[at], n);
                            if (v > 0) { count++; sum += v; }
                        }
                        b.Append("{\"cells\":").Append(count).Append(",\"sum\":").Append(sum).Append("}");
                    }
                }
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        public static void Cmd_surfaceclear(string[] args, string[] lines, string outPath)
        {
            string bad;
            string[] names = PtNames(args, 0, PtSurfaces, PtSurfaces, out bad);
            if (names == null) { Answer(outPath, Fail("no surface called " + bad)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    TerrainManager.SurfaceCell[] surf = TerrainManager.instance.RawSurface;
                    int changed = 0;
                    for (int at = 0; at < surf.Length; at++)
                    {
                        bool touched = false;
                        foreach (string n in names)
                            if (PtGetSurf(ref surf[at], n) != 0) { PtSetSurf(ref surf[at], n, 0); touched = true; }
                        if (touched) changed++;
                    }
                    int redrawn = 0;
                    if (changed > 0) { PtBlocks all = new PtBlocks(); all.All(); redrawn = PtRedraw(all); }
                    Answer(outPath, "{\"ok\":true,\"cleared\":" + Q(string.Join(" ", names)) + ",\"changed\":" + changed +
                           ",\"blocksRedrawn\":" + redrawn + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_surfacelayer(string[] args, string[] lines, string outPath)
        {
            string mode = args.Length > 0 ? args[0].ToLower() : "on";
            if (mode != "on" && mode != "off" && mode != "status") { Answer(outPath, Fail("surfacelayer [on|off|status]")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    bool changed = false;
                    int redrawn = 0;
                    if (mode != "status")
                    {
                        changed = PtSetLayer(mode == "on");
                        PtBlocks all = new PtBlocks(); all.All(); redrawn = PtRedraw(all);
                    }
                    Answer(outPath, "{\"ok\":true,\"changed\":" + (changed ? "true" : "false") + ",\"blocksRedrawn\":" + redrawn +
                           "," + PtLayerJson() + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_surfaceredraw(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    PtBlocks all = new PtBlocks(); all.All();
                    int redrawn = PtRedraw(all);
                    Answer(outPath, "{\"ok\":true,\"blocksRedrawn\":" + redrawn + "," + PtLayerJson() + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }

    // Paints the ground's raw surface (gravel, ruined, field, pavement) into the 4 m surface grid
    // of the city's bought tiles whenever the game redraws the ground there, as the roads and
    // buildings paint theirs. See the notes at the top of this file. Registered by surfaceset
    // and surfacelayer; found again by its name when a newer handlers library replaces it.
    public class PtSurfaceLayer : ITerrainManager
    {
        public void TerrainUpdated(TerrainArea heightArea, TerrainArea surfaceArea, TerrainArea zoneArea)
        {
            try { Handlers.PtPaintDetail(surfaceArea); }
            catch (Exception e) { Debug.Log("[WellingtonBridge] surface layer failed: " + e); }
        }

        public void AfterTerrainUpdate(TerrainArea heightArea, TerrainArea surfaceArea, TerrainArea zoneArea) { }
    }
}
