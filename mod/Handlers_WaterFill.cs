// Commands that set the game's water directly instead of waiting for the simulation:
//
//   waterfill [clear|keep] [level]     fill the sea where it joins the map edge (and any
//                                      designed surfaces given as data lines "i j surfaceMetres")
//                                      to set levels, still
//   watercheck [marginM] [wetCm]       dry cells under the sea level, with their cause, and
//                                      water standing on land; data lines "i j" are land cells
//                                      that may be wet (the river channel)
//   waterclamp x0 z0 x1 z1 [marginM]   one pass of the hold below, in one box
//   waterhold on SECONDS MARGIN x0 z0 x1 z1 [x0 z0 x1 z1 ...] | off | status
//                                      every SECONDS, take away water standing more than
//                                      MARGIN above the sea level (or above a ceiling given
//                                      as data lines "i j ceilingMetres") inside the boxes,
//                                      and stop it moving there
//
// Cells are the water grid's: i runs east and j north, 0 to 1080, x = i * 16 - 8640 and
// z = j * 16 - 8640. Everything here is read from the game's code (WaterSimulation.cs and
// TerrainManager.cs in cache/decompiled); see review/game_rules/opp_water.md.
//
// How it is safe: the water runs on its own thread. Before writing the water cells these
// commands park that thread with the handshake the game uses when it loads a saved map
// (WaterSimulation.Data.Deserialize): set the status to WaitingForLoad and wait until the
// thread answers ReadyForLoad, which it does between passes or by abandoning the pass it is
// in. The writes then happen on the simulation thread (AddAction), and the thread is always
// released again in a finally, or the game would wait for the water for ever.
//
// The water sees BlockHeights, not the ground that is drawn. BlockHeights only creeps towards
// BlockHeightTargets while the simulation runs; waterfill copies the targets over first, as
// waterreset does.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using System.Threading;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const int WN = 1081;                  // water cells along a side
        const BindingFlags WPriv = BindingFlags.Instance | BindingFlags.NonPublic;

        static FieldInfo WField(string name)
        {
            FieldInfo f = typeof(WaterSimulation).GetField(name, WPriv);
            if (f == null) throw new Exception("WaterSimulation has no field " + name + " in this version of the game");
            return f;
        }

        // Park the water thread as the loader does. Call on the simulation thread, and always
        // call WaterRelease afterwards with the status this gives back in found, parked or not.
        static bool WaterPark(WaterSimulation ws, int timeoutMs, out WaterSimulation.Status found)
        {
            found = WaterSimulation.Status.None;
            FieldInfo st = WField("m_simulationStatus");
            object gate = WField("m_simulationBufferLock").GetValue(ws);
            int t0 = Environment.TickCount;
            lock (gate)
            {
                WaterSimulation.Status s = (WaterSimulation.Status)st.GetValue(ws);
                found = s;
                if (s == WaterSimulation.Status.Running)
                {
                    st.SetValue(ws, WaterSimulation.Status.WaitingForLoad);
                    Monitor.PulseAll(gate);
                }
                // WaitingForLoad or ReadyForLoad: a map is loading and the loader has asked the
                // thread to park already; wait for it as the loader does and change nothing.
                // None or Terminated: there is no water thread to park.
                else if (s != WaterSimulation.Status.WaitingForLoad && s != WaterSimulation.Status.ReadyForLoad)
                    return false;
                while (true)
                {
                    s = (WaterSimulation.Status)st.GetValue(ws);
                    if (s == WaterSimulation.Status.ReadyForLoad) return true;
                    if (s == WaterSimulation.Status.Terminated) return false;
                    if (Environment.TickCount - t0 > timeoutMs) return false;
                    Monitor.Wait(gate, 1);
                }
            }
        }

        // Let the water thread go back to what it was doing when WaterPark found it: run again
        // if it was running, whether it parked or is still on its way to parking. If it was
        // already waiting or parked (a map loading, where TerrainManager turns the water back on
        // itself once the load is done), it is left as it is.
        static void WaterRelease(WaterSimulation ws, WaterSimulation.Status found)
        {
            if (found != WaterSimulation.Status.Running) return;
            try
            {
                FieldInfo st = WField("m_simulationStatus");
                object gate = WField("m_simulationBufferLock").GetValue(ws);
                lock (gate)
                {
                    WaterSimulation.Status s = (WaterSimulation.Status)st.GetValue(ws);
                    if (s == WaterSimulation.Status.WaitingForLoad || s == WaterSimulation.Status.ReadyForLoad)
                    {
                        st.SetValue(ws, WaterSimulation.Status.Running);
                        Monitor.PulseAll(gate);
                    }
                }
            }
            catch (Exception e) { Debug.Log("[WellingtonBridge] water release failed: " + e); }
        }

        // The buffer the water's next pass starts from: the last finished one, the same buffer
        // BeginRead hands out. Valid while the thread is parked.
        static WaterSimulation.Cell[] WaterCurrent(WaterSimulation ws, out WaterSimulation.Cell[][] bufs)
        {
            bufs = (WaterSimulation.Cell[][])WField("m_waterBuffers").GetValue(ws);
            uint frame = (uint)WField("m_waterFrameIndex").GetValue(ws);
            return bufs[(int)(~(frame >> 6) & 1)];
        }

        // Which 17 by 17 blocks hold water, as WaterSimulation.Data.AfterDeserialize works it out.
        static void WaterRebuildExists(WaterSimulation ws, WaterSimulation.Cell[] cells)
        {
            ulong[] e1 = (ulong[])WField("m_waterExists1").GetValue(ws);
            ulong[] e2 = (ulong[])WField("m_waterExists2").GetValue(ws);
            ulong[] e3 = (ulong[])WField("m_waterExists3").GetValue(ws);
            const int bits = (1080 + 63) >> 6;   // 17
            ulong[] e = new ulong[e1.Length];
            for (int j = 0; j < WN; j++)
            {
                int row = j * WN;
                for (int i = 0; i < WN; i++)
                    if (cells[row + i].m_height != 0) e[j / bits] |= 1UL << (i / bits);
            }
            Array.Copy(e, e1, e.Length); Array.Copy(e, e2, e.Length); Array.Copy(e, e3, e.Length);
        }

        // The sea level the player has set. The sea level tool and the terrain's drawing work from
        // m_nextSeaLevel; m_currentSeaLevel only catches up at the start of the next water pass,
        // so while paused it can still hold the old level.
        static float WaterSeaLevel(WaterSimulation ws) { return ws.m_nextSeaLevel; }

        // Basins of the water's ground g under the level (in 1/64 m): basin[k] is 0 at or above
        // it, else an id, and edge[id] says whether that basin touches the map edge, where the
        // sea comes in. Four neighbours, as the water flows.
        static int[] WaterBasins(ushort[] g, int level, out List<bool> edge)
        {
            int n = g.Length;
            int[] basin = new int[n];
            edge = new List<bool>(); edge.Add(false);
            int[] queue = new int[n];
            for (int k0 = 0; k0 < n; k0++)
            {
                if (basin[k0] != 0 || g[k0] >= level) continue;
                int id = edge.Count; bool atEdge = false;
                int qh = 0, qt = 0; queue[qt++] = k0; basin[k0] = id;
                while (qh < qt)
                {
                    int k = queue[qh++], i = k % WN, j = k / WN;
                    if (i == 0 || j == 0 || i == WN - 1 || j == WN - 1) atEdge = true;
                    if (i > 0 && basin[k - 1] == 0 && g[k - 1] < level) { basin[k - 1] = id; queue[qt++] = k - 1; }
                    if (i < WN - 1 && basin[k + 1] == 0 && g[k + 1] < level) { basin[k + 1] = id; queue[qt++] = k + 1; }
                    if (j > 0 && basin[k - WN] == 0 && g[k - WN] < level) { basin[k - WN] = id; queue[qt++] = k - WN; }
                    if (j < WN - 1 && basin[k + WN] == 0 && g[k + WN] < level) { basin[k + WN] = id; queue[qt++] = k + WN; }
                }
                edge.Add(atEdge);
            }
            return basin;
        }

        // Data lines "i j value": cell index to value in 1/64 m. Lines that don't parse are skipped.
        static Dictionary<int, int> WaterCellLines(string[] lines, bool withValue)
        {
            Dictionary<int, int> d = new Dictionary<int, int>();
            for (int li = 1; li < lines.Length; li++)
            {
                string[] p = lines[li].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                if (p.Length < (withValue ? 3 : 2)) continue;
                int i, j; float v = 0;
                if (!int.TryParse(p[0], System.Globalization.NumberStyles.Integer, Inv, out i)) continue;
                if (!int.TryParse(p[1], System.Globalization.NumberStyles.Integer, Inv, out j)) continue;
                if (withValue && !float.TryParse(p[2], System.Globalization.NumberStyles.Float, Inv, out v)) continue;
                if (i < 0 || i > 1080 || j < 0 || j > 1080) continue;
                d[j * WN + i] = withValue ? Mathf.Clamp(Mathf.RoundToInt(v * WaterUnit), 0, 65535) : 1;
            }
            return d;
        }

        // waterfill [clear|keep] [level]
        // clear (the default): every cell is emptied, then every cell whose ground (as the water
        // sees it) is under the level and joined under the level to the map edge is filled to
        // the level, and every cell given as a data line "i j surface" is filled to that surface.
        // Hollows under the level that the sea cannot reach (a cutting dug by a road, say) are
        // left as they are and counted. keep: the water already there stays, and cells are only
        // raised to those levels. Either way all water is left still (no velocity), so there is
        // no wave when it runs again. The level defaults to the sea level the player has set
        // (m_nextSeaLevel); a level given here becomes the sea level.
        public static void Cmd_waterfill(string[] args, string[] lines, string outPath)
        {
            bool keep = false; float level = float.NaN;
            try
            {
                foreach (string a in args)
                {
                    if (a == "keep") keep = true;
                    else if (a == "clear") keep = false;
                    else level = P(a);
                }
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            Dictionary<int, int> design = WaterCellLines(lines, true);
            SimulationManager.instance.AddAction(delegate
            {
                TerrainManager tm = TerrainManager.instance;
                WaterSimulation ws = tm.WaterSimulation;
                int t0 = Environment.TickCount;
                WaterSimulation.Status found = WaterSimulation.Status.None;
                try
                {
                    // the water's ground first, so the fill compares against the ground in view
                    ushort[] g = tm.BlockHeights, tg = tm.BlockHeightTargets;
                    int stale = 0;
                    for (int k = 0; k < g.Length; k++) if (g[k] != tg[k]) stale++;
                    Array.Copy(tg, g, g.Length);
                    if (!WaterPark(ws, 5000, out found)) { Answer(outPath, Fail("the water thread did not stop within 5 s; only the water's ground was brought up to date")); return; }
                    int parkedMs = Environment.TickCount - t0;
                    float lv = float.IsNaN(level) ? WaterSeaLevel(ws) : level;
                    int sea = Mathf.RoundToInt(lv * WaterUnit);
                    List<bool> edge;
                    int[] basin = WaterBasins(g, sea, out edge);
                    WaterSimulation.Cell[][] bufs;
                    WaterSimulation.Cell[] cur = WaterCurrent(ws, out bufs);
                    int seaCells = 0, enclosedSkipped = 0, designCells = 0, designDry = 0, wet = 0;
                    long before = 0, after = 0;
                    for (int k = 0; k < g.Length; k++)
                    {
                        WaterSimulation.Cell c = cur[k];
                        before += c.m_height;
                        if (!keep) c = new WaterSimulation.Cell();
                        c.m_velocityX = 0; c.m_velocityZ = 0;
                        int want = sea - g[k];
                        if (want > 0)
                        {
                            if (edge[basin[k]]) seaCells++;
                            else { enclosedSkipped++; want = 0; }
                        }
                        int surf;
                        if (design.TryGetValue(k, out surf))
                        {
                            if (surf - g[k] > want) { want = surf - g[k]; designCells++; }
                            else if (surf <= g[k]) designDry++;
                        }
                        if (want > c.m_height) c.m_height = (ushort)Mathf.Min(want, 65535);
                        if (c.m_height == 0) c.m_pollution = 0;
                        else wet++;
                        after += c.m_height;
                        bufs[0][k] = c; bufs[1][k] = c;
                    }
                    WaterRebuildExists(ws, bufs[0]);
                    for (int pz = 0; pz < 9; pz++)
                        for (int px = 0; px < 9; px++) ws.UpdatePatch(px, pz);
                    // the level filled to is the sea level from now on, so the next pass has no
                    // change of level to make (SimulateWater moves the water by next - current)
                    ws.m_currentSeaLevel = lv;
                    ws.m_nextSeaLevel = lv;
                    ws.m_resetWater = false;
                    const float m3 = WaterCell * WaterCell / WaterUnit;
                    Answer(outPath, "{\"ok\":true,\"mode\":" + Q(keep ? "keep" : "clear") + ",\"level\":" + F(lv)
                        + ",\"seaLevel\":" + F(ws.m_nextSeaLevel)
                        + ",\"blockCellsRefreshed\":" + stale + ",\"cellsUnderLevel\":" + seaCells
                        + ",\"enclosedSkipped\":" + enclosedSkipped
                        + ",\"designLines\":" + design.Count + ",\"designCellsRaised\":" + designCells
                        + ",\"designCellsAboveSurface\":" + designDry + ",\"wetCells\":" + wet
                        + ",\"volumeBeforeM3\":" + Mathf.RoundToInt(before * m3) + ",\"volumeAfterM3\":" + Mathf.RoundToInt(after * m3)
                        + ",\"waves\":" + ws.m_waterWaves.m_size + ",\"parkMs\":" + parkedMs
                        + ",\"ms\":" + (Environment.TickCount - t0) + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
                finally { WaterRelease(ws, found); }
            });
        }

        // watercheck [marginM] [wetCm]
        // Looks at every cell whose drawn ground (FinalHeights) is under the sea level and says
        // which are dry (under wetCm, default 3), in patches, with the cause:
        //   stale     the water still sees older, higher ground here (BlockHeights has not
        //             caught up with BlockHeightTargets; waterfill or waterreset fixes it)
        //   raised    a road, quay or wall that blocks water raises the water's ground above
        //             the sea here (BlockHeightTargets above FinalHeights)
        //   enclosed  the water's ground is under the sea, but no path under the sea level
        //             joins it to the map edge, where the sea comes in
        //   unreached joined to the edge, but dry: the sea has not flowed in yet, or a thin
        //             entrance loses it to evaporation as fast as it arrives
        // And every patch of land, more than marginM (default 0.25) above the sea in the water's
        // ground, with water on it deeper than 10 cm, leaving out cells given as data lines
        // "i j" (the river channel).
        public static void Cmd_watercheck(string[] args, string[] lines, string outPath)
        {
            float margin = 0.25f, wetCm = 3f;
            try
            {
                if (args.Length > 0) margin = P(args[0]);
                if (args.Length > 1) wetCm = P(args[1]);
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            try
            {
                TerrainManager tm = TerrainManager.instance;
                WaterSimulation ws = tm.WaterSimulation;
                ushort[] g = tm.BlockHeights, t = tm.BlockHeightTargets, f = tm.FinalHeights;
                int n = g.Length;
                ushort[] h = new ushort[n];
                WaterSimulation.Cell[] cells = ws.BeginRead();
                try { for (int k = 0; k < n; k++) h[k] = cells[k].m_height; }
                finally { ws.EndRead(); }
                Dictionary<int, int> allowed = WaterCellLines(lines, false);
                int sea = Mathf.RoundToInt(WaterSeaLevel(ws) * WaterUnit);
                int dryUnits = Mathf.Max(1, Mathf.RoundToInt(wetCm / 100f * WaterUnit));
                int landUnits = sea + Mathf.RoundToInt(margin * WaterUnit);
                int floodUnits = Mathf.RoundToInt(0.1f * WaterUnit);

                // basins in the water's ground under the sea level, and which touch the edge
                List<bool> basinEdge;
                int[] basin = WaterBasins(g, sea, out basinEdge);
                int[] queue = new int[n];
                // each basin's lowest rim cell: the lowest ground the water would have to cross
                int[] rim = new int[basinEdge.Count];
                for (int r = 0; r < rim.Length; r++) rim[r] = -1;
                for (int k = 0; k < n; k++)
                {
                    if (g[k] < sea) continue;
                    int i = k % WN, j = k / WN;
                    for (int s = 0; s < 4; s++)
                    {
                        int m = s == 0 ? (i > 0 ? k - 1 : -1) : s == 1 ? (i < WN - 1 ? k + 1 : -1)
                              : s == 2 ? (j > 0 ? k - WN : -1) : (j < WN - 1 ? k + WN : -1);
                        if (m < 0 || basin[m] == 0) continue;
                        int bm = basin[m];
                        if (rim[bm] < 0 || g[k] < g[rim[bm]]) rim[bm] = k;
                    }
                }

                // cause of each dry cell under the sea: 1 stale, 2 raised, 3 enclosed, 4 unreached
                byte[] cause = new byte[n];
                int under = 0, underWet = 0;
                int[] causeCount = new int[5];
                for (int k = 0; k < n; k++)
                {
                    if (f[k] >= sea) continue;
                    under++;
                    if (h[k] >= dryUnits) { underWet++; continue; }
                    byte c;
                    if (g[k] >= sea) c = (byte)(t[k] >= sea ? 2 : 1);
                    else c = (byte)(basinEdge[basin[k]] ? 4 : 3);
                    cause[k] = c; causeCount[c]++;
                }
                string[] causeName = { "", "stale", "raised", "enclosed", "unreached" };

                // patches of dry cells
                List<string> dryPatches = new List<string>();
                List<int> drySizes = new List<int>();
                int[] seen = new int[n];
                int patchId = 0;
                for (int k0 = 0; k0 < n; k0++)
                {
                    if (cause[k0] == 0 || seen[k0] != 0) continue;
                    patchId++;
                    int qh = 0, qt = 0; queue[qt++] = k0; seen[k0] = patchId;
                    int[] cc = new int[5]; long sx = 0, sz = 0; int minF = 65535;
                    Dictionary<int, bool> basins = new Dictionary<int, bool>();
                    while (qh < qt)
                    {
                        int k = queue[qh++], i = k % WN, j = k / WN;
                        cc[cause[k]]++; sx += i; sz += j; if (f[k] < minF) minF = f[k];
                        if (basin[k] != 0) basins[basin[k]] = true;
                        int[] nb = { i > 0 ? k - 1 : -1, i < WN - 1 ? k + 1 : -1, j > 0 ? k - WN : -1, j < WN - 1 ? k + WN : -1 };
                        foreach (int m in nb)
                            if (m >= 0 && cause[m] != 0 && seen[m] == 0) { seen[m] = patchId; queue[qt++] = m; }
                    }
                    int main = 1;
                    for (int c = 2; c <= 4; c++) if (cc[c] > cc[main]) main = c;
                    StringBuilder p = new StringBuilder("{\"cells\":" + qt + ",\"x\":" + F(sx / (float)qt * WaterCell - WaterHalf)
                        + ",\"z\":" + F(sz / (float)qt * WaterCell - WaterHalf) + ",\"cause\":" + Q(causeName[main])
                        + ",\"stale\":" + cc[1] + ",\"raised\":" + cc[2] + ",\"enclosed\":" + cc[3] + ",\"unreached\":" + cc[4]
                        + ",\"lowestGround\":" + F(minF / WaterUnit));
                    if (cc[3] > 0)
                    {
                        // the lowest way out of the enclosed basins: the lowest cell on their rim
                        int best = -1;
                        foreach (int bk in basins.Keys)
                            if (!basinEdge[bk] && rim[bk] >= 0 && (best < 0 || g[rim[bk]] < g[best])) best = rim[bk];
                        if (best >= 0)
                            p.Append(",\"spill\":{\"x\":" + F(best % WN * WaterCell - WaterHalf) + ",\"z\":" + F(best / WN * WaterCell - WaterHalf)
                                + ",\"waterGround\":" + F(g[best] / WaterUnit) + ",\"drawnGround\":" + F(f[best] / WaterUnit)
                                + ",\"byRoad\":" + (t[best] > f[best] + 16 ? "true" : "false") + "}");
                    }
                    dryPatches.Add(p.Append("}").ToString());
                    drySizes.Add(qt);
                }

                // water standing on land
                List<string> floodPatches = new List<string>();
                List<int> floodSizes = new List<int>();
                int flooded = 0;
                for (int k0 = 0; k0 < n; k0++)
                {
                    if (seen[k0] != 0 || g[k0] < landUnits || h[k0] < floodUnits || allowed.ContainsKey(k0)) continue;
                    patchId++;
                    int qh = 0, qt = 0; queue[qt++] = k0; seen[k0] = patchId;
                    long sx = 0, sz = 0; int maxD = 0, maxS = 0, minG = 65535;
                    while (qh < qt)
                    {
                        int k = queue[qh++], i = k % WN, j = k / WN;
                        sx += i; sz += j;
                        if (h[k] > maxD) maxD = h[k];
                        if (g[k] + h[k] > maxS) maxS = g[k] + h[k];
                        if (g[k] < minG) minG = g[k];
                        int[] nb = { i > 0 ? k - 1 : -1, i < WN - 1 ? k + 1 : -1, j > 0 ? k - WN : -1, j < WN - 1 ? k + WN : -1 };
                        foreach (int m in nb)
                            if (m >= 0 && seen[m] == 0 && g[m] >= landUnits && h[m] >= floodUnits && !allowed.ContainsKey(m))
                            { seen[m] = patchId; queue[qt++] = m; }
                    }
                    flooded += qt;
                    floodPatches.Add("{\"cells\":" + qt + ",\"x\":" + F(sx / (float)qt * WaterCell - WaterHalf)
                        + ",\"z\":" + F(sz / (float)qt * WaterCell - WaterHalf) + ",\"deepest\":" + F(maxD / WaterUnit)
                        + ",\"highestSurface\":" + F(maxS / WaterUnit) + ",\"lowestGround\":" + F(minG / WaterUnit) + "}");
                    floodSizes.Add(qt);
                }

                int stale = 0;
                for (int k = 0; k < n; k++) if (g[k] != t[k]) stale++;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"seaLevel\":" + F(WaterSeaLevel(ws))
                    + ",\"waterSeaLevel\":" + F(ws.m_currentSeaLevel)
                    + ",\"paused\":" + (SimulationManager.instance.SimulationPaused ? "true" : "false")
                    + ",\"waves\":" + ws.m_waterWaves.m_size
                    + ",\"blockCellsStale\":" + stale
                    + ",\"underSea\":" + under + ",\"underSeaWet\":" + underWet + ",\"underSeaDry\":" + (under - underWet)
                    + ",\"dryStale\":" + causeCount[1] + ",\"dryRaised\":" + causeCount[2]
                    + ",\"dryEnclosed\":" + causeCount[3] + ",\"dryUnreached\":" + causeCount[4]
                    + ",\"floodedCells\":" + flooded + ",\"allowedCells\":" + allowed.Count
                    + ",\"dryPatches\":[");
                AppendLargest(b, dryPatches, drySizes, 40);
                b.Append("],\"floodPatches\":[");
                AppendLargest(b, floodPatches, floodSizes, 40);
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        static void AppendLargest(StringBuilder b, List<string> items, List<int> sizes, int most)
        {
            int[] order = new int[items.Count];
            for (int i = 0; i < order.Length; i++) order[i] = i;
            Array.Sort(order, delegate (int a, int c) { return sizes[c].CompareTo(sizes[a]); });
            for (int i = 0; i < order.Length && i < most; i++) b.Append(i > 0 ? "," : "").Append(items[order[i]]);
        }

        // ---- holding the levels ----

        static readonly List<int[]> holdBoxes = new List<int[]>();     // i0 j0 i1 j1
        static Dictionary<int, int> holdCeilings = new Dictionary<int, int>();
        static float holdMargin = 0.3f, holdSeconds = 4f;
        static bool holdOn, holdPending;
        static int holdLast, holdPasses, holdCellsTotal;
        static long holdRemovedTotal;

        static int[] WaterBox(float x0, float z0, float x1, float z1)
        {
            return new int[] {
                Mathf.Clamp(Mathf.FloorToInt((Mathf.Min(x0, x1) + WaterHalf) / WaterCell), 0, WaterRes),
                Mathf.Clamp(Mathf.FloorToInt((Mathf.Min(z0, z1) + WaterHalf) / WaterCell), 0, WaterRes),
                Mathf.Clamp(Mathf.CeilToInt((Mathf.Max(x0, x1) + WaterHalf) / WaterCell), 0, WaterRes),
                Mathf.Clamp(Mathf.CeilToInt((Mathf.Max(z0, z1) + WaterHalf) / WaterCell), 0, WaterRes) };
        }

        // One clamp, on the simulation thread. Returns {cells clamped, water removed in 1/64 m}.
        static long[] WaterClampNow(List<int[]> boxes, Dictionary<int, int> ceilings, float margin)
        {
            TerrainManager tm = TerrainManager.instance;
            WaterSimulation ws = tm.WaterSimulation;
            WaterSimulation.Status found = WaterSimulation.Status.None;
            try
            {
                if (!WaterPark(ws, 3000, out found)) return null;
                ushort[] g = tm.BlockHeights;
                int top = Mathf.RoundToInt((WaterSeaLevel(ws) + margin) * WaterUnit);
                WaterSimulation.Cell[][] bufs;
                WaterSimulation.Cell[] cur = WaterCurrent(ws, out bufs);
                long cells = 0, removed = 0;
                foreach (int[] bx in boxes)
                    for (int j = bx[1]; j <= bx[3]; j++)
                        for (int i = bx[0]; i <= bx[2]; i++)
                        {
                            int k = j * WN + i;
                            WaterSimulation.Cell c = cur[k];
                            if (c.m_height == 0) continue;
                            int ceiling;
                            if (!ceilings.TryGetValue(k, out ceiling)) ceiling = top;
                            int over = g[k] + c.m_height - ceiling;
                            if (over <= 0) continue;
                            if (over > c.m_height) over = c.m_height;
                            if (c.m_pollution != 0) c.m_pollution = (ushort)(c.m_pollution - (long)c.m_pollution * over / c.m_height);
                            c.m_height = (ushort)(c.m_height - over);
                            if (c.m_height == 0) c.m_pollution = 0;
                            c.m_velocityX = 0; c.m_velocityZ = 0;
                            bufs[0][k] = c; bufs[1][k] = c;
                            cells++; removed += over;
                        }
                return new long[] { cells, removed };
            }
            finally { WaterRelease(ws, found); }
        }

        // waterclamp x0 z0 x1 z1 [marginM]   with optional data lines "i j ceilingMetres"
        public static void Cmd_waterclamp(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 4) { Answer(outPath, Fail("waterclamp x0 z0 x1 z1 [marginM]")); return; }
            List<int[]> boxes = new List<int[]>(); float margin = 0.3f;
            try
            {
                boxes.Add(WaterBox(P(args[0]), P(args[1]), P(args[2]), P(args[3])));
                if (args.Length > 4) margin = P(args[4]);
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            Dictionary<int, int> ceilings = WaterCellLines(lines, true);
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    long[] r = WaterClampNow(boxes, ceilings, margin);
                    if (r == null) { Answer(outPath, Fail("the water thread did not stop within 3 s; nothing was changed")); return; }
                    Answer(outPath, "{\"ok\":true,\"cells\":" + r[0] + ",\"removedM3\":" + Mathf.RoundToInt(r[1] * WaterCell * WaterCell / WaterUnit)
                        + ",\"ceilings\":" + ceilings.Count + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string HoldStatus()
        {
            return "{\"ok\":true,\"on\":" + (holdOn ? "true" : "false") + ",\"seconds\":" + F(holdSeconds)
                + ",\"margin\":" + F(holdMargin) + ",\"boxes\":" + holdBoxes.Count + ",\"ceilings\":" + holdCeilings.Count
                + ",\"passes\":" + holdPasses + ",\"cellsClamped\":" + holdCellsTotal
                + ",\"removedM3\":" + Mathf.RoundToInt(holdRemovedTotal * WaterCell * WaterCell / WaterUnit) + "}";
        }

        // waterhold on SECONDS MARGIN x0 z0 x1 z1 [x0 z0 x1 z1 ...]   (data lines "i j ceiling")
        // waterhold off | status
        // While on, and only while the simulation runs, clamps the boxes every SECONDS. Each
        // clamp stops the water thread once, which costs at most the pass it was in. The hold
        // lives in this copy of the handlers: reloading the handlers (build_mod.py --handlers)
        // ends it.
        public static void Cmd_waterhold(string[] args, string[] lines, string outPath)
        {
            string mode = args.Length > 0 ? args[0] : "status";
            if (mode == "off") { holdOn = false; Answer(outPath, HoldStatus()); return; }
            if (mode != "on") { Answer(outPath, HoldStatus()); return; }
            if (args.Length < 7 || (args.Length - 3) % 4 != 0)
            { Answer(outPath, Fail("waterhold on SECONDS MARGIN x0 z0 x1 z1 [x0 z0 x1 z1 ...] | off | status")); return; }
            List<int[]> boxes = new List<int[]>();
            float seconds, margin;
            try
            {
                seconds = Mathf.Max(0.5f, P(args[1])); margin = P(args[2]);
                for (int a = 3; a + 3 < args.Length; a += 4)
                    boxes.Add(WaterBox(P(args[a]), P(args[a + 1]), P(args[a + 2]), P(args[a + 3])));
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            bool wasOn = holdOn;
            holdBoxes.Clear(); holdBoxes.AddRange(boxes);
            holdCeilings = WaterCellLines(lines, true);
            holdSeconds = seconds; holdMargin = margin;
            holdPasses = 0; holdCellsTotal = 0; holdRemovedTotal = 0;
            holdLast = Environment.TickCount;
            holdOn = true;
            if (!wasOn)
            {
                Job job = new Job();
                job.Frames = 1;
                job.Step = delegate
                {
                    if (!holdOn) return true;
                    if (holdPending || SimulationManager.instance.SimulationPaused) return false;
                    if (Environment.TickCount - holdLast < holdSeconds * 1000f) return false;
                    holdLast = Environment.TickCount;
                    holdPending = true;
                    List<int[]> bx = new List<int[]>(holdBoxes);
                    Dictionary<int, int> ce = holdCeilings;
                    float mg = holdMargin;
                    SimulationManager.instance.AddAction(delegate
                    {
                        try
                        {
                            long[] r = WaterClampNow(bx, ce, mg);
                            if (r != null) { holdPasses++; holdCellsTotal += (int)r[0]; holdRemovedTotal += r[1]; }
                        }
                        catch (Exception e) { Debug.Log("[WellingtonBridge] water hold failed: " + e); holdOn = false; }
                        finally { holdPending = false; }
                    });
                    return false;
                };
                jobs.Add(job);
            }
            Answer(outPath, HoldStatus());
        }
    }
}
