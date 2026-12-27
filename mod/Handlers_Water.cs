// Commands for the game's water: water sources, sampling the water surface, and pausing
// the simulation so water can flow. See Handlers.cs for how commands arrive.
//
// How the game's water sources work, read from the game's own code (WaterTool and
// WaterSimulation.SimulateWater):
//   - Sources live in TerrainManager.instance.WaterSimulation.m_waterSources. A source's id
//     is its index in that list plus one. A released source keeps its slot with m_type 0.
//   - The Map Editor's water tool makes type 1 (natural) sources, with the input and output
//     positions both at the point clicked on the ground, m_inputRate = m_outputRate =
//     capacity slider × 65535, and m_target = surface height in metres × 64.
//   - Each water step a natural source adds up to m_outputRate (in 1/64 m of depth, summed
//     over cells) to the cells within sqrt(rate) × 0.4 + 10 metres of it, but only up to
//     the target height, and takes away water that stands above the target within the
//     same kind of radius. So it holds the water near it at the target height.
//   - Water depth is kept per 16 m cell in 1/64 m, in a grid 1081 cells across.
//   - Every fourth water step, every wet cell loses 1/64 m: the game's evaporation. The
//     map edges are held at the sea level and refill what evaporates, but an enclosed
//     harbour like Wellington's can't draw enough through its entrance and sinks several
//     metres below the sea level unless sources inside it hold it up. A river fed by one
//     source runs thin for the same reason.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const float WaterUnit = 64f;          // water and terrain heights are stored in 1/64 m
        const int WaterRes = 1080;            // cells across the water grid, less one
        const float WaterCell = 16f;          // metres per water cell
        const float WaterHalf = 8640f;        // half the map's width in metres

        static string WSource(int index, WaterSource s)
        {
            return "{\"id\":" + (index + 1)
                + ",\"type\":" + s.m_type
                + ",\"input\":" + V(s.m_inputPosition)
                + ",\"output\":" + V(s.m_outputPosition)
                + ",\"target\":" + F(s.m_target / WaterUnit)
                + ",\"inputRate\":" + s.m_inputRate
                + ",\"outputRate\":" + s.m_outputRate
                + ",\"water\":" + s.m_water
                + ",\"flow\":" + s.m_flow
                + ",\"pollution\":" + s.m_pollution
                + ",\"ground\":" + F(Ground(s.m_outputPosition.x, s.m_outputPosition.z))
                + "}";
        }

        // watersources: every water source, the fields a WaterSource has, and the sea level
        public static void Cmd_watersources(string[] args, string[] lines, string outPath)
        {
            try
            {
                WaterSimulation ws = TerrainManager.instance.WaterSimulation;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"fields\":[");
                FieldInfo[] fields = typeof(WaterSource).GetFields(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance);
                for (int i = 0; i < fields.Length; i++)
                    b.Append(i > 0 ? "," : "").Append(Q(fields[i].FieldType.Name + " " + fields[i].Name));
                b.Append("],\"seaLevel\":").Append(F(ws.m_currentSeaLevel))
                 .Append(",\"nextSeaLevel\":").Append(F(ws.m_nextSeaLevel))
                 .Append(",\"paused\":").Append(SimulationManager.instance.SimulationPaused ? "true" : "false")
                 .Append(",\"listSize\":").Append(ws.m_waterSources.m_size)
                 .Append(",\"sources\":[");
                bool first = true;
                WaterSource[] buf = ws.m_waterSources.m_buffer;
                for (int i = 0; i < ws.m_waterSources.m_size; i++)
                {
                    if (buf[i].m_type == WaterSource.TYPE_NONE && !(args.Length > 0 && args[0] == "all")) continue;
                    if (!first) b.Append(",");
                    first = false;
                    b.Append(WSource(i, buf[i]));
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // wateradd x z target rate [type]
        // A source on the ground at x z that fills to the target height in metres, with input
        // and output rate as given (the editor's capacity slider gives 0 to 65535). Type 1,
        // natural, unless given.
        public static void Cmd_wateradd(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 4) { Answer(outPath, Fail("wateradd x z target rate [type]")); return; }
            float x, z, target; uint rate; ushort type = WaterSource.TYPE_NATURAL;
            try
            {
                x = P(args[0]); z = P(args[1]); target = P(args[2]);
                rate = uint.Parse(args[3], Inv);
                if (args.Length > 4) type = ushort.Parse(args[4], Inv);
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Vector3 pos = new Vector3(x, Ground(x, z), z);
                    WaterSource s = new WaterSource();
                    s.m_type = type;
                    s.m_inputPosition = pos;
                    s.m_outputPosition = pos;
                    s.m_inputRate = rate;
                    s.m_outputRate = rate;
                    s.m_target = (ushort)Mathf.Clamp((int)(target * 63.99902f), 0, 65535);
                    ushort id;
                    WaterSimulation ws = TerrainManager.instance.WaterSimulation;
                    if (!ws.CreateWaterSource(out id, s)) { Answer(outPath, Fail("source not created")); return; }
                    Answer(outPath, "{\"ok\":true,\"source\":" + WSource(id - 1, ws.m_waterSources.m_buffer[id - 1]) + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // waterset id target rate    change an existing source's target height and rates
        public static void Cmd_waterset(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 3) { Answer(outPath, Fail("waterset id target rate")); return; }
            ushort id; float target; uint rate;
            try { id = ushort.Parse(args[0], Inv); target = P(args[1]); rate = uint.Parse(args[2], Inv); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    WaterSimulation ws = TerrainManager.instance.WaterSimulation;
                    if (id < 1 || id > ws.m_waterSources.m_size || ws.m_waterSources.m_buffer[id - 1].m_type == WaterSource.TYPE_NONE)
                    { Answer(outPath, Fail("no source " + id)); return; }
                    WaterSource s = ws.LockWaterSource(id);
                    s.m_target = (ushort)Mathf.Clamp((int)(target * 63.99902f), 0, 65535);
                    s.m_inputRate = rate;
                    s.m_outputRate = rate;
                    ws.UnlockWaterSource(id, s);
                    Answer(outPath, "{\"ok\":true,\"source\":" + WSource(id - 1, ws.m_waterSources.m_buffer[id - 1]) + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // waterremove id [id ...] | waterremove all
        public static void Cmd_waterremove(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 1) { Answer(outPath, Fail("waterremove id [id ...] | all")); return; }
            bool all = args[0] == "all";
            List<ushort> ids = new List<ushort>();
            try { if (!all) foreach (string a in args) ids.Add(ushort.Parse(a, Inv)); }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    WaterSimulation ws = TerrainManager.instance.WaterSimulation;
                    if (all)
                        for (int i = 0; i < ws.m_waterSources.m_size; i++)
                            if (ws.m_waterSources.m_buffer[i].m_type != WaterSource.TYPE_NONE) ids.Add((ushort)(i + 1));
                    int n = 0;
                    foreach (ushort id in ids)
                    {
                        if (id < 1 || id > ws.m_waterSources.m_size) continue;
                        if (ws.m_waterSources.m_buffer[id - 1].m_type == WaterSource.TYPE_NONE) continue;
                        ws.ReleaseWaterSource(id);
                        n++;
                    }
                    Answer(outPath, "{\"ok\":true,\"removed\":" + n + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // watersample [x z ...]   and/or data lines "x z"
        // For each point: the ground, the water surface the game draws (smoothed), and the water
        // depth and flow in the nearest water cell.
        public static void Cmd_watersample(string[] args, string[] lines, string outPath)
        {
            try
            {
                List<Vector2> pts = new List<Vector2>();
                for (int i = 0; i + 1 < args.Length; i += 2) pts.Add(new Vector2(P(args[i]), P(args[i + 1])));
                for (int li = 1; li < lines.Length; li++)
                {
                    string[] p = lines[li].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    if (p.Length >= 2) pts.Add(new Vector2(P(p[0]), P(p[1])));
                }
                TerrainManager tm = TerrainManager.instance;
                WaterSimulation ws = tm.WaterSimulation;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"seaLevel\":" + F(ws.m_nextSeaLevel) + ",\"points\":[");
                WaterSimulation.Cell[] cells = ws.BeginRead();
                try
                {
                    for (int i = 0; i < pts.Count; i++)
                    {
                        float x = pts[i].x, z = pts[i].y;
                        float ground = Ground(x, z);
                        float surface = tm.SampleRawHeightSmoothWithWater(new Vector3(x, 0, z), false, 0f);
                        int cx = Mathf.Clamp(Mathf.RoundToInt((x + WaterHalf) / WaterCell), 0, WaterRes);
                        int cz = Mathf.Clamp(Mathf.RoundToInt((z + WaterHalf) / WaterCell), 0, WaterRes);
                        WaterSimulation.Cell c = cells[cz * (WaterRes + 1) + cx];
                        b.Append(i > 0 ? "," : "").Append("[").Append(F(x)).Append(",").Append(F(z))
                         .Append(",").Append(F(ground)).Append(",").Append(F(surface))
                         .Append(",").Append(F(c.m_height / WaterUnit))
                         .Append(",").Append(c.m_velocityX).Append(",").Append(c.m_velocityZ).Append("]");
                    }
                }
                finally { ws.EndRead(); }
                b.Append("],\"columns\":[\"x\",\"z\",\"ground\",\"surface\",\"cellDepth\",\"velocityX\",\"velocityZ\"]}");
                Answer(outPath, b.ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // waterbox x0 z0 x1 z1
        // Water depth in centimetres for every water cell in the box, row by row from the
        // south-west corner, with the terrain height of each cell in decimetres: groundDm is the
        // heightmap (RawHeights), blockDm the ground the water sees (BlockHeights, raised by
        // roads that block water and late to follow terrain changes while paused), finalDm the
        // ground that is drawn (FinalHeights), targetDm what blockDm is moving towards
        // (BlockHeightTargets, which waterfill and waterreset copy over at once).
        public static void Cmd_waterbox(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 4) { Answer(outPath, Fail("waterbox x0 z0 x1 z1")); return; }
            try
            {
                int cx0 = Mathf.Clamp(Mathf.FloorToInt((P(args[0]) + WaterHalf) / WaterCell), 0, WaterRes);
                int cz0 = Mathf.Clamp(Mathf.FloorToInt((P(args[1]) + WaterHalf) / WaterCell), 0, WaterRes);
                int cx1 = Mathf.Clamp(Mathf.CeilToInt((P(args[2]) + WaterHalf) / WaterCell), 0, WaterRes);
                int cz1 = Mathf.Clamp(Mathf.CeilToInt((P(args[3]) + WaterHalf) / WaterCell), 0, WaterRes);
                ushort[] heights = TerrainManager.instance.RawHeights;
                ushort[] block = TerrainManager.instance.BlockHeights, fin = TerrainManager.instance.FinalHeights;
                ushort[] tgt = TerrainManager.instance.BlockHeightTargets;
                WaterSimulation ws = TerrainManager.instance.WaterSimulation;
                StringBuilder d = new StringBuilder(), h = new StringBuilder(), bh = new StringBuilder(), fh = new StringBuilder(), th = new StringBuilder();
                WaterSimulation.Cell[] cells = ws.BeginRead();
                try
                {
                    for (int cz = cz0; cz <= cz1; cz++)
                        for (int cx = cx0; cx <= cx1; cx++)
                        {
                            int k = cz * (WaterRes + 1) + cx;
                            if (d.Length > 0) { d.Append(","); h.Append(","); bh.Append(","); fh.Append(","); th.Append(","); }
                            d.Append(Mathf.RoundToInt(cells[k].m_height / WaterUnit * 100f));
                            h.Append(Mathf.RoundToInt(heights[k] / WaterUnit * 10f));
                            bh.Append(Mathf.RoundToInt(block[k] / WaterUnit * 10f));
                            fh.Append(Mathf.RoundToInt(fin[k] / WaterUnit * 10f));
                            th.Append(Mathf.RoundToInt(tgt[k] / WaterUnit * 10f));
                        }
                }
                finally { ws.EndRead(); }
                Answer(outPath, "{\"ok\":true,\"x0\":" + F(cx0 * WaterCell - WaterHalf) + ",\"z0\":" + F(cz0 * WaterCell - WaterHalf)
                    + ",\"cell\":" + F(WaterCell) + ",\"nx\":" + (cx1 - cx0 + 1) + ",\"nz\":" + (cz1 - cz0 + 1)
                    + ",\"depthCm\":[" + d + "],\"groundDm\":[" + h + "],\"blockDm\":[" + bh + "],\"finalDm\":[" + fh + "],\"targetDm\":[" + th + "]}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // waterpause 1|0   pause or run the simulation (water only flows while it runs)
        public static void Cmd_waterpause(string[] args, string[] lines, string outPath)
        {
            try
            {
                if (args.Length == 0)
                {
                    Answer(outPath, "{\"ok\":true,\"paused\":" + (SimulationManager.instance.SimulationPaused ? "true" : "false")
                        + ",\"frame\":" + SimulationManager.instance.m_currentFrameIndex + "}");
                    return;
                }
                bool pause = args[0] == "1" || args[0] == "on" || args[0] == "true";
                // The setter tells the guide manager, which dispatches to the main thread and throws
                // when it is already on it ("Already in the same thread"), so set it from the
                // simulation thread, which runs its actions while paused too.
                SimulationManager.instance.AddAction(delegate
                {
                    try
                    {
                        SimulationManager.instance.SimulationPaused = pause;
                        Answer(outPath, "{\"ok\":true,\"paused\":" + (SimulationManager.instance.SimulationPaused ? "true" : "false")
                            + ",\"frame\":" + SimulationManager.instance.m_currentFrameIndex + "}");
                    }
                    catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
                });
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // waterreset   ask the water simulation to start again from the sea level, as the
        // editor's reset button does: everything above the sea drains away
        public static void Cmd_waterreset(string[] args, string[] lines, string outPath)
        {
            // The water reads BlockHeights, which only creeps towards BlockHeightTargets (the ground
            // the user sees) while the simulation runs. After a terrain load with the game paused the
            // water still sees the old ground, so parts of the sea stayed dry. Copy the targets over
            // first, on the simulation thread after any queued terrain update, then reset.
            // See review/game_rules/opp_water.md.
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    TerrainManager tm = TerrainManager.instance;
                    int changed = 0;
                    for (int i = 0; i < tm.BlockHeights.Length; i++)
                        if (tm.BlockHeights[i] != tm.BlockHeightTargets[i]) changed++;
                    Array.Copy(tm.BlockHeightTargets, tm.BlockHeights, tm.BlockHeights.Length);
                    tm.WaterSimulation.m_resetWater = true;
                    Answer(outPath, "{\"ok\":true,\"blockCellsRefreshed\":" + changed + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
