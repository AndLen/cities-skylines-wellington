// Faster network builds and clears, a box rebuild, and a way to time them.
//
// Why this exists (review/game_rules/opp_fastbuild.md): making a piece only marks it for an
// update. The cost comes when the game works the marks through, because each node and segment
// then calls TerrainModify.UpdateArea, and that flushes the whole terrain recompute whenever the
// pending box would more than double. The game hands out node and segment slots at random and
// walks the marks in slot order, so the old build and clear feed it pieces from all over the map
// in turn and may flush once per piece. These commands make the order the game sees
// spatially tidy instead:
//
//   fastclear [box X0 Z0 X1 Z1] Prefab A|Prefab B|...   (or "all")
//       Like clear, but releases the segments sorted along a Hilbert curve of 32 m cells, so
//       each release's terrain update sits next to the last. With a box it removes only the segments
//       that have an end node or the middle of their two ends inside the box, and the nodes
//       left with nothing.
//
//   fastbuild [cluster N] [box X0 Z0 X1 Z1] [norefresh]   then the same data lines as build
//       Like build, but makes the segments in the same Hilbert order and drains the game's
//       update marks (NetManager.SimulationStep(0), then one guarded terrain flush) after every
//       N segments (default 16; 0 drains once at the end), all inside one simulation action.
//       Nodes are made the first time a segment needs them, with their P line applied at once.
//       Without a box, nodes no segment uses are made at the end, as build does.
//       With a box, only the segments chosen by the same rule as fastclear's are made, and a
//       node is first looked for among the nodes already in the game (same service, within 1 m
//       across and 2 m in height); that is how the rebuilt pieces join the ones left outside
//       the box. "unmatched" counts the nodes outside the box that had to be made new although
//       a segment the box leaves alone still ends there, which means a piece now ends in the air:
//       widen the box. (A node outside the box whose segments are all picked was released by
//       fastclear with its last segment, so making it new is right and is not counted.)
//       "moved" counts reused nodes more
//       than 0.1 m from the file's height.
//       norefresh leaves the terrain flush to the game's own rule, for timing.
//
//   settle
//       Answers from the start of the next simulation tick, after the managers have stepped
//       through the tick in which the last command ran, with the tick index and whether any
//       network or terrain update is still pending. A script times a build or clear for real by
//       sending it, then settle until nothing is pending (an answer from inside a build's own
//       action comes before the net and terrain updates of that tick, so it times only the cheap
//       part).
//
// Every answer gives milliseconds spent inside the action, split into making pieces ("msMake"),
// draining marks ("msDrain") and flushing terrain ("msRefresh").
//
// The old build and clear in Handlers.cs are left exactly as they were, for comparison and as the
// default.
//
// UNTESTED: none of this has been run in the game. It was compiled against the game's libraries
// only. In particular these are unchecked:
//   - that calling NetManager.SimulationStep(0) from inside an action is harmless (the reading of
//     the decompiled code says it is the same call the game makes on every paused tick);
//   - that the fast build gives the same network and ground as build (compare dumps and the
//     final terrain; see scripts/compare_dumps.py). Node slots and build indices will differ,
//     because the game picks them at random; the order of segments at a node could differ too,
//     which might change which piece a junction node takes its looks from;
//   - that it is faster at all, and which cluster size is best (try 4, 16 and 64, and 0);
//   - the box rebuild's joins at the box edge, and whether reused nodes look right;
//   - that fastclear with a box leaves nothing behind (dump and look for segments in the box).
//
// Written for C# 3 and .NET 3.5, which is what the game's Mono runtime supports.

using System;
using System.Collections.Generic;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const float FastCell = 32f;

        class FastBox
        {
            public bool On;
            public float X0, Z0, X1, Z1;
            public bool In(float x, float z) { return x >= X0 && x <= X1 && z >= Z0 && z <= Z1; }
            // the rule both fastclear and fastbuild use to pick a segment: an end, or the middle
            // of its two ends, inside the box
            public bool Picks(Vector3 a, Vector3 b)
            {
                return In(a.x, a.z) || In(b.x, b.z) || In((a.x + b.x) * 0.5f, (a.z + b.z) * 0.5f);
            }
        }

        class FastOptions
        {
            public FastBox Box = new FastBox();
            public int Cluster = 16;
            public bool Refresh = true;
            public int Next;          // index of the first argument that is not an option
            public string Error;
        }

        static FastOptions ParseFast(string[] args)
        {
            FastOptions o = new FastOptions();
            int i = 0;
            try
            {
                while (i < args.Length)
                {
                    if (args[i] == "box" && i + 4 < args.Length)
                    {
                        float x0 = P(args[i + 1]), z0 = P(args[i + 2]), x1 = P(args[i + 3]), z1 = P(args[i + 4]);
                        o.Box.On = true;
                        o.Box.X0 = Mathf.Min(x0, x1); o.Box.X1 = Mathf.Max(x0, x1);
                        o.Box.Z0 = Mathf.Min(z0, z1); o.Box.Z1 = Mathf.Max(z0, z1);
                        i += 5;
                    }
                    else if (args[i] == "cluster" && i + 1 < args.Length) { o.Cluster = int.Parse(args[i + 1], Inv); i += 2; }
                    else if (args[i] == "norefresh") { o.Refresh = false; i++; }
                    else break;
                }
            }
            catch (Exception e) { o.Error = "bad option: " + e.Message; }
            o.Next = i;
            return o;
        }

        // Sort key along a Hilbert curve over 32 m cells, then by position inside the cell. A
        // Hilbert curve keeps runs of consecutive pieces close together: on the built roads, 16
        // pieces in a row span about 480 m (median), where rows of 128 m cells across the whole
        // map spanned about 1.9 km, because a row's pieces are far apart.
        struct FastKey : IComparable<FastKey>
        {
            public long Cell;
            public float X, Z;
            public int Index;
            public int CompareTo(FastKey o)
            {
                int c = Cell.CompareTo(o.Cell);
                if (c != 0) return c;
                c = X.CompareTo(o.X);
                if (c != 0) return c;
                c = Z.CompareTo(o.Z);
                return c != 0 ? c : Index.CompareTo(o.Index);
            }
        }

        const int HilbertSide = 2048;      // cells a side: 2048 x 32 m covers -20 km to 45 km

        static long Hilbert(int x, int y)
        {
            long d = 0;
            for (int s = HilbertSide / 2; s > 0; s /= 2)
            {
                int rx = (x & s) > 0 ? 1 : 0, ry = (y & s) > 0 ? 1 : 0;
                d += (long)s * s * ((3 * rx) ^ ry);
                if (ry == 0)
                {
                    if (rx == 1) { x = s - 1 - x; y = s - 1 - y; }
                    int t = x; x = y; y = t;
                }
            }
            return d;
        }

        static FastKey MakeKey(float x, float z, int index)
        {
            int tx = Mathf.Clamp((int)Math.Floor((x + 20000f) / FastCell), 0, HilbertSide - 1);
            int tz = Mathf.Clamp((int)Math.Floor((z + 20000f) / FastCell), 0, HilbertSide - 1);
            FastKey k = new FastKey();
            k.Cell = Hilbert(tx, tz);
            k.X = x;
            k.Z = z;
            k.Index = index;
            return k;
        }

        static string Ms(System.Diagnostics.Stopwatch sw) { return sw.Elapsed.TotalMilliseconds.ToString("0", Inv); }

        // Works the game's update marks through now, then flushes the terrain that is pending, if
        // any. This is what the simulation thread does on every paused tick; doing it here keeps
        // the marks to a handful of neighbouring pieces.
        static void FastDrain(bool refresh, System.Diagnostics.Stopwatch drain, System.Diagnostics.Stopwatch flush)
        {
            drain.Start();
            NetManager.instance.SimulationStep(0);
            drain.Stop();
            if (!refresh) return;
            TerrainManager tm = TerrainManager.instance;
            if (tm.m_modifyingHeights || tm.m_modifyingSurface || tm.m_modifyingZones)
            {
                flush.Start();
                TerrainModify.RefreshAllModifications();
                flush.Stop();
            }
        }

        // ---- settle ----

        static void Cmd_settle(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                NetManager nm = NetManager.instance;
                TerrainManager tm = TerrainManager.instance;
                bool pending = nm.m_nodesUpdated || nm.m_segmentsUpdated
                    || tm.m_modifyingHeights || tm.m_modifyingSurface || tm.m_modifyingZones;
                Answer(outPath, "{\"ok\":true,\"tick\":" + SimulationManager.instance.m_currentTickIndex
                    + ",\"pending\":" + (pending ? "true" : "false")
                    + ",\"nodes\":" + nm.m_nodeCount + ",\"segments\":" + nm.m_segmentCount + "}");
            });
        }

        // ---- fastclear ----

        static void Cmd_fastclear(string[] args, string[] lines, string outPath)
        {
            FastOptions o = ParseFast(args);
            if (o.Error != null) { Answer(outPath, Fail(o.Error)); return; }
            string joined = string.Join(" ", args, o.Next, args.Length - o.Next);
            bool all = joined.Trim() == "all";
            Dictionary<string, bool> names = new Dictionary<string, bool>();
            foreach (string s in joined.Split('|')) if (s.Trim().Length > 0) names[s.Trim()] = true;
            if (!all && names.Count == 0) { Answer(outPath, Fail("say which prefabs, or all")); return; }
            FastBox box = o.Box;
            SimulationManager.instance.AddAction(delegate
            {
                System.Diagnostics.Stopwatch sw = System.Diagnostics.Stopwatch.StartNew();
                uint tick = SimulationManager.instance.m_currentTickIndex;
                NetManager nm = NetManager.instance;
                NetSegment[] sb = nm.m_segments.m_buffer;
                NetNode[] nb = nm.m_nodes.m_buffer;
                List<FastKey> order = new List<FastKey>();
                for (int i = 1; i < sb.Length; i++)
                {
                    if ((sb[i].m_flags & NetSegment.Flags.Created) == 0 || (sb[i].m_flags & NetSegment.Flags.Deleted) != 0) continue;
                    NetInfo info = sb[i].Info;
                    if (!all && (info == null || !names.ContainsKey(info.name))) continue;
                    Vector3 a = nb[sb[i].m_startNode].m_position, b = nb[sb[i].m_endNode].m_position;
                    if (box.On && !box.Picks(a, b)) continue;
                    order.Add(MakeKey((a.x + b.x) * 0.5f, (a.z + b.z) * 0.5f, i));
                }
                order.Sort();
                int segs = 0, nodes = 0;
                foreach (FastKey k in order)
                {
                    if ((sb[k.Index].m_flags & NetSegment.Flags.Created) == 0) continue;
                    nm.ReleaseSegment((ushort)k.Index, false);
                    segs++;
                }
                // nodes left with no segment (ReleaseSegment already takes most of them)
                List<FastKey> norder = new List<FastKey>();
                for (int i = 1; i < nb.Length; i++)
                {
                    if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || nb[i].CountSegments() > 0) continue;
                    NetInfo info = nb[i].Info;
                    if (!all && (info == null || !names.ContainsKey(info.name))) continue;
                    Vector3 p = nb[i].m_position;
                    if (box.On && !box.In(p.x, p.z)) continue;
                    norder.Add(MakeKey(p.x, p.z, i));
                }
                norder.Sort();
                foreach (FastKey k in norder)
                {
                    if ((nb[k.Index].m_flags & NetNode.Flags.Created) == 0 || nb[k.Index].CountSegments() > 0) continue;
                    nm.ReleaseNode((ushort)k.Index);
                    nodes++;
                }
                Answer(outPath, "{\"ok\":true,\"segments\":" + segs + ",\"nodes\":" + nodes
                    + ",\"box\":" + (box.On ? "true" : "false") + ",\"ms\":" + Ms(sw) + ",\"tick\":" + tick + "}");
            });
        }

        // ---- fastbuild ----

        class FNode { public string Key; public Vector3 Pos; public string Prefab; public string Place; public int Line; }
        class FSeg { public string A, B; public bool Invert; public Vector3 Sd, Ed; public string Prefab; public int Line; }

        class Candidate { public ushort Id; public Vector3 Pos; public ItemClass.Service Service; public bool Used; }

        static void Cmd_fastbuild(string[] args, string[] lines, string outPath)
        {
            FastOptions o = ParseFast(args);
            if (o.Error != null) { Answer(outPath, Fail(o.Error)); return; }
            if (o.Cluster < 0) { Answer(outPath, Fail("cluster must be 0 or more")); return; }

            // read the data lines here, on the main thread, so the action does only game work
            System.Diagnostics.Stopwatch parse = System.Diagnostics.Stopwatch.StartNew();
            Dictionary<string, FNode> fnodes = new Dictionary<string, FNode>();
            List<FNode> nodeOrder = new List<FNode>();
            List<FSeg> fsegs = new List<FSeg>();
            List<string> errors = new List<string>();
            for (int li = 1; li < lines.Length; li++)
            {
                string line = lines[li].Trim();
                if (line.Length == 0) continue;
                string[] p = line.Split(' ');
                try
                {
                    if (p[0] == "N")
                    {
                        FNode n = new FNode();
                        n.Key = p[1]; n.Pos = new Vector3(P(p[2]), P(p[3]), P(p[4])); n.Prefab = Rest(p, 5); n.Line = li;
                        fnodes[n.Key] = n;
                        nodeOrder.Add(n);
                    }
                    else if (p[0] == "P")
                    {
                        FNode n;
                        if (fnodes.TryGetValue(p[1], out n)) n.Place = p[2];
                        else errors.Add("line " + li + ": unknown node " + p[1]);
                    }
                    else if (p[0] == "S")
                    {
                        FSeg s = new FSeg();
                        s.A = p[1]; s.B = p[2]; s.Invert = p[3] == "1";
                        s.Sd = new Vector3(P(p[4]), P(p[5]), P(p[6]));
                        s.Ed = new Vector3(P(p[7]), P(p[8]), P(p[9]));
                        s.Prefab = Rest(p, 10); s.Line = li;
                        fsegs.Add(s);
                    }
                }
                catch (Exception e) { errors.Add("line " + li + ": " + e.Message); }
            }
            parse.Stop();
            FastOptions opt = o;

            SimulationManager.instance.AddAction(delegate
            {
                System.Diagnostics.Stopwatch total = System.Diagnostics.Stopwatch.StartNew();
                System.Diagnostics.Stopwatch make = new System.Diagnostics.Stopwatch();
                System.Diagnostics.Stopwatch drain = new System.Diagnostics.Stopwatch();
                System.Diagnostics.Stopwatch flush = new System.Diagnostics.Stopwatch();
                uint tick = SimulationManager.instance.m_currentTickIndex;
                NetManager nm = NetManager.instance;
                SimulationManager sm = SimulationManager.instance;
                NetNode[] nb = nm.m_nodes.m_buffer;
                Dictionary<string, NetInfo> infos = new Dictionary<string, NetInfo>();
                Dictionary<string, ushort> ids = new Dictionary<string, ushort>();
                Dictionary<string, bool> failed = new Dictionary<string, bool>();
                StringBuilder map = new StringBuilder();
                StringBuilder segList = new StringBuilder();
                int madeNodes = 0, madeSegs = 0, reused = 0, unmatched = 0, moved = 0, drains = 0, picked = 0;

                // nodes already in the game, for the box rebuild to join on to
                List<Candidate> cands = new List<Candidate>();
                if (opt.Box.On)
                {
                    for (int i = 1; i < nb.Length; i++)
                    {
                        if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || (nb[i].m_flags & NetNode.Flags.Deleted) != 0) continue;
                        NetInfo info = nb[i].Info;
                        if (info == null || info.m_class == null) continue;
                        Candidate c = new Candidate();
                        c.Id = (ushort)i; c.Pos = nb[i].m_position; c.Service = info.m_class.m_service;
                        cands.Add(c);
                    }
                }

                // choose and sort the segments
                List<FastKey> order = new List<FastKey>();
                // nodes that still have a segment the box does not pick. fastclear releases a node
                // once its last segment goes, even outside the box, so a node outside the box with
                // every segment picked (a dead end just past the edge) is rightly made new and is
                // not "unmatched"
                Dictionary<string, bool> keptOutside = new Dictionary<string, bool>();
                for (int i = 0; i < fsegs.Count; i++)
                {
                    FNode a, b;
                    if (!fnodes.TryGetValue(fsegs[i].A, out a) || !fnodes.TryGetValue(fsegs[i].B, out b))
                    { errors.Add("line " + fsegs[i].Line + ": unknown node"); continue; }
                    if (opt.Box.On && !opt.Box.Picks(a.Pos, b.Pos))
                    {
                        // a segment the box leaves alone keeps its ends in the game
                        keptOutside[a.Key] = true;
                        keptOutside[b.Key] = true;
                        continue;
                    }
                    order.Add(MakeKey((a.Pos.x + b.Pos.x) * 0.5f, (a.Pos.z + b.Pos.z) * 0.5f, i));
                }
                order.Sort();
                picked = order.Count;

                // makes the node the first time it is needed (or finds it, in a box rebuild)
                Func<string, ushort> ensure = delegate(string key)
                {
                    ushort id;
                    if (ids.TryGetValue(key, out id)) return id;
                    if (failed.ContainsKey(key)) return 0;
                    FNode n = fnodes[key];
                    NetInfo info = Find(infos, n.Prefab);
                    if (info == null) { errors.Add("line " + n.Line + ": no prefab " + n.Prefab); failed[key] = true; return 0; }
                    bool found = false;
                    if (opt.Box.On && info.m_class != null)
                    {
                        Candidate best = null;
                        float bestD = float.MaxValue;
                        foreach (Candidate c in cands)
                        {
                            if (c.Used || c.Service != info.m_class.m_service) continue;
                            float dx = c.Pos.x - n.Pos.x, dz = c.Pos.z - n.Pos.z, dy = c.Pos.y - n.Pos.y;
                            if (dx * dx + dz * dz > 1f || Mathf.Abs(dy) > 2f) continue;
                            float d = dx * dx + dz * dz + dy * dy;
                            if (d < bestD) { bestD = d; best = c; }
                        }
                        if (best != null)
                        {
                            best.Used = true;
                            id = best.Id;
                            found = true;
                            reused++;
                            if (Mathf.Abs(best.Pos.y - n.Pos.y) > 0.1f) moved++;
                        }
                        else if (!opt.Box.In(n.Pos.x, n.Pos.z) && keptOutside.ContainsKey(key)) unmatched++;
                    }
                    if (!found)
                    {
                        if (!nm.CreateNode(out id, ref sm.m_randomizer, info, n.Pos, sm.m_currentBuildIndex))
                        { errors.Add("line " + n.Line + ": node not created"); failed[key] = true; return 0; }
                        sm.m_currentBuildIndex++;
                        madeNodes++;
                    }
                    ids[key] = id;
                    if (map.Length > 0) map.Append(",");
                    map.Append(Q(key)).Append(":").Append(id);
                    if (n.Place != null)
                    {
                        Vector3 pos = nb[id].m_position;
                        float h = pos.y - Ground(pos.x, pos.z);
                        NetNode.Flags f = nb[id].m_flags & ~(NetNode.Flags.Underground | NetNode.Flags.OnGround);
                        if (n.Place == "U") f |= NetNode.Flags.Underground;
                        else if (n.Place == "G") f |= NetNode.Flags.OnGround;
                        nb[id].m_flags = f;
                        nb[id].m_elevation = (byte)Mathf.Clamp(Mathf.RoundToInt(Mathf.Abs(h)), 0, 255);
                        nm.UpdateNode(id);
                    }
                    return id;
                };

                int inCluster = 0;
                foreach (FastKey k in order)
                {
                    FSeg s = fsegs[k.Index];
                    try
                    {
                        make.Start();
                        NetInfo info = Find(infos, s.Prefab);
                        if (info == null) { errors.Add("line " + s.Line + ": no prefab " + s.Prefab); make.Stop(); continue; }
                        ushort a = ensure(s.A), z = ensure(s.B);
                        if (a == 0 || z == 0) { errors.Add("line " + s.Line + ": unknown node"); make.Stop(); continue; }
                        ushort seg;
                        bool made = nm.CreateSegment(out seg, ref sm.m_randomizer, info, a, z, s.Sd, s.Ed,
                                                     sm.m_currentBuildIndex, sm.m_currentBuildIndex, s.Invert);
                        make.Stop();
                        if (!made) { errors.Add("line " + s.Line + ": segment not created"); continue; }
                        sm.m_currentBuildIndex++;
                        madeSegs++;
                        if (segList.Length > 0) segList.Append(",");
                        segList.Append(seg);
                    }
                    catch (Exception e) { make.Stop(); errors.Add("line " + s.Line + ": " + e.Message); }
                    if (opt.Cluster > 0 && ++inCluster >= opt.Cluster)
                    {
                        FastDrain(opt.Refresh, drain, flush);
                        drains++;
                        inCluster = 0;
                    }
                }
                // a whole build also makes the nodes no segment uses, as build does
                if (!opt.Box.On)
                {
                    make.Start();
                    foreach (FNode n in nodeOrder)
                    {
                        if (ids.ContainsKey(n.Key) || failed.ContainsKey(n.Key)) continue;
                        try { ensure(n.Key); }
                        catch (Exception e) { errors.Add("line " + n.Line + ": " + e.Message); }
                    }
                    make.Stop();
                }
                FastDrain(opt.Refresh, drain, flush);
                drains++;

                StringBuilder ans = new StringBuilder("{\"ok\":true,\"nodes\":" + madeNodes + ",\"segments\":" + madeSegs + ",\"ids\":{");
                ans.Append(map).Append("},\"segmentIds\":[").Append(segList).Append("],\"errors\":[");
                for (int i = 0; i < errors.Count && i < 200; i++) ans.Append(i > 0 ? "," : "").Append(Q(errors[i]));
                ans.Append("],\"errorCount\":").Append(errors.Count)
                   .Append(",\"box\":").Append(opt.Box.On ? "true" : "false")
                   .Append(",\"picked\":").Append(picked)
                   .Append(",\"reused\":").Append(reused)
                   .Append(",\"unmatched\":").Append(unmatched)
                   .Append(",\"moved\":").Append(moved)
                   .Append(",\"cluster\":").Append(opt.Cluster)
                   .Append(",\"drains\":").Append(drains)
                   .Append(",\"msParse\":").Append(Ms(parse))
                   .Append(",\"msMake\":").Append(Ms(make))
                   .Append(",\"msDrain\":").Append(Ms(drain))
                   .Append(",\"msRefresh\":").Append(Ms(flush))
                   .Append(",\"ms\":").Append(Ms(total))
                   .Append(",\"tick\":").Append(tick).Append("}");
                Answer(outPath, ans.ToString());
            });
        }
    }
}
