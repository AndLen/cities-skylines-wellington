// Zoning commands, for a saved CITY only (a map cannot hold zoning). scripts/make_zoning.py makes
// the plan and sends these; they refuse to run unless the game has a city loaded.
//
// How the game keeps zones (from the decompiled ZoneBlock, ZoneTool and RoadAI.CreateZoneBlocks):
// building a road piece with zoning makes up to four ZoneBlocks beside it, held in
// ZoneManager.m_blocks. A block has a position, an angle and a RowCount (1 to 8). With
// col = (cos angle, sin angle) x 8 and row = (col.z, -col.x), the cell in column j (0 to 3, 0
// nearest the road) and row i has its centre at position + (j - 3.5) col + (i - 3.5) row. Bit
// (i << 3 | j) of m_valid says the cell exists; m_shared marks cells another block also covers;
// m_occupied1 and m_occupied2 mark cells under buildings. GetZone(j, i) and SetZone(j, i, zone)
// read and write the zone (ItemClass.Zone: 0 unzoned, 2 residential low, 3 residential high,
// 4 commercial low, 5 commercial high, 6 industrial, 7 office). After setting cells the zone tool
// calls RefreshZoning(blockID), which works out the occupied cells again, redraws the zone colours
// and tells the buildings and districts; these commands do the same, on the simulation thread.
//
//   zoneapply [dry] [overwrite] [box x0 z0 x1 z1]
//            data line: the full path of a plan raster (cache/zoning/zones_8m.bin): a header line
//            "WZONES n cell west_x north_z" and then n x n bytes, row 0 at the north edge. Each
//            valid cell of each block (with its centre in the box, if given) takes the plan's zone
//            at its centre. A 0 in the plan leaves the cell alone. Cells that already have a
//            different zone are left alone unless overwrite. dry changes nothing and reports
//            what would change. Replies with counts by zone.
//   zonestat [box x0 z0 x1 z1]
//            the number of blocks, and of valid cells of each zone, in the box or the whole map
//   zoneclear [dry] [all] box x0 z0 x1 z1
//            unzones the cells in the box: only those without a building on them, or with all
//            every cell. A box is required.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.Collections.Generic;
using System.IO;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static readonly string[] ZnNames = { "Unzoned", "Distant", "ResidentialLow", "ResidentialHigh",
                                             "CommercialLow", "CommercialHigh", "Industrial", "Office" };

        class ZnPlan { public int N; public float Cell, West, North; public byte[] Data; public int Offset; public string Path; public DateTime Stamp; }
        static ZnPlan znCache;

        class ZnArgs { public bool Dry, Overwrite, All, HasBox; public float X0, Z0, X1, Z1; }

        static ZnArgs ZnParse(string[] args)
        {
            ZnArgs a = new ZnArgs();
            for (int k = 0; k < args.Length; k++)
            {
                string s = args[k].ToLowerInvariant();
                if (s == "dry") a.Dry = true;
                else if (s == "overwrite") a.Overwrite = true;
                else if (s == "all") a.All = true;
                else if (s == "box")
                {
                    if (k + 4 >= args.Length) throw new Exception("box needs x0 z0 x1 z1");
                    float x0 = P(args[k + 1]), z0 = P(args[k + 2]), x1 = P(args[k + 3]), z1 = P(args[k + 4]);
                    a.X0 = Math.Min(x0, x1); a.X1 = Math.Max(x0, x1); a.Z0 = Math.Min(z0, z1); a.Z1 = Math.Max(z0, z1);
                    a.HasBox = true;
                    k += 4;
                }
                else throw new Exception("unknown word: " + args[k]);
            }
            return a;
        }

        // null when a city is loaded, otherwise why not
        static string ZnNotCity()
        {
            ItemClass.Availability mode = ToolManager.instance.m_properties.m_mode;
            if ((mode & ItemClass.Availability.Game) == 0)
                return "zoning needs a city (a saved game), and the game is in " + mode + " mode";
            return null;
        }

        static ZnPlan ZnLoad(string path)
        {
            if (!File.Exists(path)) throw new Exception("no plan at " + path);
            DateTime stamp = File.GetLastWriteTimeUtc(path);
            if (znCache != null && znCache.Path == path && znCache.Stamp == stamp) return znCache;
            byte[] data = File.ReadAllBytes(path);
            int nl = Array.IndexOf(data, (byte)'\n');
            if (nl < 0 || nl > 200) throw new Exception("the plan has no header line");
            string[] h = Encoding.ASCII.GetString(data, 0, nl).Split(' ');
            if (h.Length != 5 || h[0] != "WZONES") throw new Exception("the plan's header is not WZONES n cell west north");
            ZnPlan p = new ZnPlan();
            p.N = int.Parse(h[1], Inv); p.Cell = P(h[2]); p.West = P(h[3]); p.North = P(h[4]);
            p.Data = data; p.Offset = nl + 1; p.Path = path; p.Stamp = stamp;
            if (data.Length - p.Offset != p.N * p.N) throw new Exception("the plan should have " + (p.N * p.N) + " cells and has " + (data.Length - p.Offset));
            znCache = p;
            return p;
        }

        static int ZnAt(ZnPlan p, float x, float z)
        {
            int c = (int)Math.Floor((x - p.West) / p.Cell);
            int r = (int)Math.Floor((p.North - z) / p.Cell);
            if (c < 0 || r < 0 || c >= p.N || r >= p.N) return 0;
            int v = p.Data[p.Offset + r * p.N + c];
            return v >= 2 && v <= 7 ? v : 0;
        }

        static bool ZnInBox(ZnArgs a, float x, float z)
        {
            return !a.HasBox || (x >= a.X0 && x <= a.X1 && z >= a.Z0 && z <= a.Z1);
        }

        // a block whose centre is more than 46 m outside the box cannot have a cell in it (as ZoneTool tests)
        static bool ZnNear(ZnArgs a, Vector3 pos)
        {
            return !a.HasBox || (pos.x > a.X0 - 46f && pos.x < a.X1 + 46f && pos.z > a.Z0 - 46f && pos.z < a.Z1 + 46f);
        }

        // calls visit(block id, column j, row i, centre x, centre z, bit) for each valid cell of each live block near the box
        delegate void ZnVisit(ushort b, int j, int i, float x, float z, ulong bit);

        static int ZnEach(ZnArgs a, ZnVisit visit)
        {
            ZoneBlock[] buf = ZoneManager.instance.m_blocks.m_buffer;
            int blocks = 0;
            for (int b = 1; b < buf.Length; b++)
            {
                if ((buf[b].m_flags & (ZoneBlock.FLAG_CREATED | ZoneBlock.FLAG_DELETED)) != ZoneBlock.FLAG_CREATED) continue;
                Vector3 pos = buf[b].m_position;
                if (!ZnNear(a, pos)) continue;
                blocks++;
                int rows = buf[b].RowCount;
                float ang = buf[b].m_angle;
                float cx = Mathf.Cos(ang) * 8f, cz = Mathf.Sin(ang) * 8f;   // col
                float rx = cz, rz = -cx;                                     // row
                ulong valid = buf[b].m_valid;
                for (int i = 0; i < rows; i++)
                    for (int j = 0; j < 4; j++)
                    {
                        ulong bit = 1UL << ((i << 3) | j);
                        if ((valid & bit) == 0) continue;
                        float x = pos.x + (j - 3.5f) * cx + (i - 3.5f) * rx;
                        float z = pos.z + (j - 3.5f) * cz + (i - 3.5f) * rz;
                        if (!ZnInBox(a, x, z)) continue;
                        visit((ushort)b, j, i, x, z, bit);
                    }
            }
            return blocks;
        }

        static string ZnCounts(int[] counts)
        {
            StringBuilder s = new StringBuilder("{");
            bool first = true;
            for (int z = 0; z < counts.Length; z++)
            {
                if (counts[z] == 0) continue;
                if (!first) s.Append(',');
                s.Append(Q(ZnNames[z])).Append(':').Append(counts[z]);
                first = false;
            }
            return s.Append('}').ToString();
        }

        static string ZnBox(ZnArgs a)
        {
            return a.HasBox ? "[" + F(a.X0) + "," + F(a.Z0) + "," + F(a.X1) + "," + F(a.Z1) + "]" : "null";
        }

        public static void Cmd_zoneapply(string[] args, string[] lines, string outPath)
        {
            ZnArgs a;
            ZnPlan plan;
            try
            {
                string why = ZnNotCity();
                if (why != null) { Answer(outPath, Fail(why)); return; }
                a = ZnParse(args);
                if (lines.Length < 2 || lines[1].Trim() == "") throw new Exception("zoneapply [dry] [overwrite] [box x0 z0 x1 z1], then a line with the plan file's path");
                plan = ZnLoad(lines[1].Trim());
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ZoneBlock[] buf = ZoneManager.instance.m_blocks.m_buffer;
                    int[] set = new int[8], same = new int[8], kept = new int[8];
                    int cells = 0, inPlan = 0, underBuildings = 0;
                    Dictionary<ushort, bool> touched = new Dictionary<ushort, bool>();
                    int blocks = ZnEach(a, delegate(ushort b, int j, int i, float x, float z, ulong bit)
                    {
                        bool shared = (buf[b].m_shared & bit) != 0;   // another block has the same cell: set both, count once
                        if (!shared) cells++;
                        int want = ZnAt(plan, x, z);
                        if (want == 0) return;
                        if (!shared) inPlan++;
                        int cur = (int)buf[b].GetZone(j, i);
                        if (cur == want) { if (!shared) same[want]++; return; }
                        if (cur != 0 && !a.Overwrite) { if (!shared) kept[cur]++; return; }
                        if (!shared)
                        {
                            set[want]++;
                            if (cur != 0 && ((buf[b].m_occupied1 | buf[b].m_occupied2) & bit) != 0) underBuildings++;
                        }
                        if (!a.Dry && buf[b].SetZone(j, i, (ItemClass.Zone)want)) touched[b] = true;
                    });
                    foreach (ushort b in touched.Keys) buf[b].RefreshZoning(b);
                    Answer(outPath, "{\"ok\":true,\"dry\":" + (a.Dry ? "true" : "false") + ",\"overwrite\":" + (a.Overwrite ? "true" : "false")
                        + ",\"box\":" + ZnBox(a) + ",\"plan\":" + Q(plan.Path) + ",\"blocks\":" + blocks + ",\"cells\":" + cells
                        + ",\"inPlan\":" + inPlan + ",\"set\":" + ZnCounts(set) + ",\"alreadyRight\":" + ZnCounts(same)
                        + ",\"keptOtherZone\":" + ZnCounts(kept) + ",\"rezonedUnderBuildings\":" + underBuildings
                        + ",\"blocksChanged\":" + touched.Count + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_zonestat(string[] args, string[] lines, string outPath)
        {
            ZnArgs a;
            try
            {
                string why = ZnNotCity();
                if (why != null) { Answer(outPath, Fail(why)); return; }
                a = ZnParse(args);
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ZoneBlock[] buf = ZoneManager.instance.m_blocks.m_buffer;
                    int[] counts = new int[8];
                    int occupied = 0;
                    int blocks = ZnEach(a, delegate(ushort b, int j, int i, float x, float z, ulong bit)
                    {
                        if ((buf[b].m_shared & bit) != 0) return;
                        int v = (int)buf[b].GetZone(j, i);
                        counts[v >= 0 && v <= 7 ? v : 1]++;
                        if (((buf[b].m_occupied1 | buf[b].m_occupied2) & bit) != 0) occupied++;
                    });
                    Answer(outPath, "{\"ok\":true,\"box\":" + ZnBox(a) + ",\"blocks\":" + blocks + ",\"blockCount\":" + ZoneManager.instance.m_blockCount
                        + ",\"cells\":" + ZnCounts(counts) + ",\"underBuildings\":" + occupied + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_zoneclear(string[] args, string[] lines, string outPath)
        {
            ZnArgs a;
            try
            {
                string why = ZnNotCity();
                if (why != null) { Answer(outPath, Fail(why)); return; }
                a = ZnParse(args);
                if (!a.HasBox) throw new Exception("zoneclear [dry] [all] box x0 z0 x1 z1: a box is required");
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    ZoneBlock[] buf = ZoneManager.instance.m_blocks.m_buffer;
                    int[] cleared = new int[8];
                    int keptUnderBuildings = 0;
                    Dictionary<ushort, bool> touched = new Dictionary<ushort, bool>();
                    int blocks = ZnEach(a, delegate(ushort b, int j, int i, float x, float z, ulong bit)
                    {
                        int cur = (int)buf[b].GetZone(j, i);
                        if (cur < 2) return;
                        bool shared = (buf[b].m_shared & bit) != 0;
                        if (!a.All && ((buf[b].m_occupied1 | buf[b].m_occupied2) & bit) != 0) { if (!shared) keptUnderBuildings++; return; }
                        if (!shared) cleared[cur]++;
                        if (!a.Dry && buf[b].SetZone(j, i, ItemClass.Zone.Unzoned)) touched[b] = true;
                    });
                    foreach (ushort b in touched.Keys) buf[b].RefreshZoning(b);
                    Answer(outPath, "{\"ok\":true,\"dry\":" + (a.Dry ? "true" : "false") + ",\"box\":" + ZnBox(a) + ",\"blocks\":" + blocks
                        + ",\"cleared\":" + ZnCounts(cleared) + ",\"keptUnderBuildings\":" + keptUnderBuildings
                        + ",\"blocksChanged\":" + touched.Count + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
