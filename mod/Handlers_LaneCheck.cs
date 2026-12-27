// lanecheck and route: does the network work for traffic, by the game's own rules. Both only
// read; neither changes the network, the game's settings or anything that is saved.
//
//   lanecheck              faults in the lane links at every node, for cars and for trains
//   route [maxlen=M] [timeout=S]
//   key kind segA laneA offA segB laneB offB      (one line per route; kind is car or train)
//                          asks the game's own path finder for each route and says which it found
//
// lanecheck works the links out the way the path finder does (PathFind.ProcessItemMain and
// ProcessItemCosts; Handlers_Lanes.cs has the car rules and review/game_rules/opp_lanes.md where
// they come from). Trains follow the same ring walk, but the path finder also refuses a link
// whose two pieces leave the node less than the pieces' turning limit apart (m_maxTurnAngleCos),
// and a piece with Flags2.ForbidTurn, so both are copied here. It reports, for each kind:
//   stuck       a lane that arrives at a node and has no lane to go on to
//   noentry     a lane that leaves a node and that no lane leads into
//   headon      a node where two or more one-way pieces meet with all of them pointing in, or
//               all pointing out (a road that runs one way and then the other)
//   ring        a node whose ring of right-hand neighbours misses some of its pieces, so the
//               path finder skips the turns into them
//   gap         a loose end (a node with one piece) that lies within a few metres of another
//               node or piece of the same kind that it is not joined to: the road or track
//               carries on, but the game made no connection
//   noarrows    a lane arriving at a junction whose arrows point at no lane (the game will still
//               route through it, at a higher cost; listed for the record)
//   dead        a piece the path finder will not use (Collapsed, PathFailed or Flooded)
// Every fault carries the node, its position, flags and the game's own problem flags, and the
// pieces and lane indices concerned. Loose ends at the map edge are left to check_lanes.py, which
// knows where outside connections go.
//
// route hands each route to PathManager.CreatePath with a stable path (no random costs) and
// waits for the path-finding threads, then reads back whether a path was found, its length and
// the pieces it uses, and releases every path unit. Positions are a segment, a lane and an offset
// 0 to 255 along the segment; the lane is its index in the piece, or "f" or "b" for the first lane
// of the kind that runs start to end or end to start (after the Invert flag). maxlen is the path finder's cost cut-off
// (the game's cars use 20000; too small gives a false "no route"). Nothing else is changed: the
// path units come from the same pool vehicles use, and all are released before the answer.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Text;
using ColossalFramework;
using ColossalFramework.Math;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        // one kind of traffic: which lanes it uses and whether the turning limit applies
        class LcKind
        {
            public string Name;
            public NetInfo.LaneType LaneType;
            public VehicleInfo.VehicleType Vehicle;
            public VehicleInfo.VehicleCategory Category;
            public bool Angle;
        }

        static readonly LcKind[] LcKinds = {
            new LcKind { Name = "car", LaneType = NetInfo.LaneType.Vehicle, Vehicle = VehicleInfo.VehicleType.Car,
                         Category = VehicleInfo.VehicleCategory.PassengerCar, Angle = false },
            new LcKind { Name = "train", LaneType = NetInfo.LaneType.Vehicle, Vehicle = VehicleInfo.VehicleType.Train,
                         Category = VehicleInfo.VehicleCategory.PassengerTrain, Angle = true },
        };

        static LcKind LcKindNamed(string name)
        {
            foreach (LcKind k in LcKinds) if (k.Name == name) return k;
            return null;
        }

        static bool LcUses(NetInfo info, LcKind k)
        {
            if (info == null || info.m_lanes == null) return false;
            foreach (NetInfo.Lane L in info.m_lanes) if (L.CheckType(k.LaneType, k.Vehicle, k.Category)) return true;
            return false;
        }

        // the direction a segment leaves the node along
        static Vector3 LcDirAt(ref NetSegment s, ushort node)
        {
            return s.m_startNode == node ? s.m_startDirection : s.m_endDirection;
        }

        // ProcessItemCosts' turn test for non-car lanes: true when the link from target s1 into
        // item s2 at the node is refused
        static bool LcTurnRefused(ushort node, ref NetSegment s2, ref NetSegment s1, NetNode[] nodes)
        {
            float lim = 1f;
            if (!s1.m_overridePathFindDirectionLimit)
                lim = 0.01f - Mathf.Min(s1.Info.m_maxTurnAngleCos, s2.Info.m_maxTurnAngleCos);
            if ((s1.m_flags2 & NetSegment.Flags2.ForbidTurn) != 0 && (nodes[node].m_flags & NetNode.Flags.End) == 0)
                lim = -0.99f;
            if (lim >= 1f) return false;
            Vector3 v = LcDirAt(ref s2, node), w = LcDirAt(ref s1, node);
            return v.x * w.x + v.z * w.z >= lim;
        }

        class LcLane { public ushort Seg; public int Index; public uint Id; public int Links; }

        public static void Cmd_lanecheck(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, LaneCheckJson()); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string LaneCheckJson()
        {
            NetManager nm = NetManager.instance;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            NetSegment[] segs = nm.m_segments.m_buffer;
            NetLane[] lanes = nm.m_lanes.m_buffer;
            const NetSegment.Flags dead = NetSegment.Flags.Collapsed | NetSegment.Flags.PathFailed | NetSegment.Flags.Flooded;

            StringBuilder f = new StringBuilder();
            Dictionary<string, int> counts = new Dictionary<string, int>();
            Dictionary<string, int> nodeCount = new Dictionary<string, int>();
            Dictionary<string, int> laneCount = new Dictionary<string, int>();
            foreach (LcKind k in LcKinds) { nodeCount[k.Name] = 0; laneCount[k.Name] = 0; }

            // the fault writer
            Func<string, LcKind, int, string, string> head = delegate(string what, LcKind k, int n, string extra)
            {
                string key = k.Name + " " + what;
                int c; counts.TryGetValue(key, out c); counts[key] = c + 1;
                return "{\"fault\":" + Q(what) + ",\"kind\":" + Q(k.Name) + ",\"node\":" + n
                    + ",\"pos\":" + V(nodes[n].m_position)
                    + ",\"flags\":" + Q(nodes[n].m_flags.ToString())
                    + ",\"problems\":" + Q(nodes[n].m_problems.m_Problems1.ToString()
                        + ((ulong)nodes[n].m_problems.m_Problems2 != 0UL ? ", " + nodes[n].m_problems.m_Problems2.ToString() : ""))
                    + extra + "}";
            };
            Action<string> add = delegate(string s) { if (f.Length > 0) f.Append(","); f.Append(s); };

            foreach (LcKind k in LcKinds)
            {
                // ---- dead pieces
                for (int i = 1; i < segs.Length; i++)
                {
                    if ((segs[i].m_flags & NetSegment.Flags.Created) == 0 || (segs[i].m_flags & dead) == 0) continue;
                    if (!LcUses(segs[i].Info, k)) continue;
                    add(head("dead", k, segs[i].m_startNode, ",\"segs\":[" + i + "],\"segFlags\":" + Q(segs[i].m_flags.ToString())));
                }

                for (int n = 1; n < nodes.Length; n++)
                {
                    if ((nodes[n].m_flags & NetNode.Flags.Created) == 0) continue;
                    ushort node = (ushort)n;
                    List<ushort> here = new List<ushort>();
                    for (int j = 0; j < 8; j++)
                    {
                        ushort s = nodes[n].GetSegment(j);
                        if (s != 0 && LcUses(segs[s].Info, k)) here.Add(s);
                    }
                    if (here.Count == 0) continue;
                    nodeCount[k.Name]++;

                    // the lanes of this kind arriving at and leaving the node
                    List<LcLane> arr = new List<LcLane>(), lea = new List<LcLane>();
                    Dictionary<ushort, int> inOf = new Dictionary<ushort, int>(), outOf = new Dictionary<ushort, int>();
                    foreach (ushort s in here)
                    {
                        NetInfo info = segs[s].Info;
                        bool atStart = segs[s].m_startNode == node;
                        int ni = 0, no = 0;
                        uint lid = segs[s].m_lanes;
                        for (int i = 0; i < info.m_lanes.Length && lid != 0; i++)
                        {
                            NetInfo.Lane L = info.m_lanes[i];
                            if (L.CheckType(k.LaneType, k.Vehicle, k.Category))
                            {
                                NetInfo.Direction d = LaneRealDir(L, ref segs[s]);
                                if (LaneArrives(d, atStart)) { arr.Add(new LcLane { Seg = s, Index = i, Id = lid }); ni++; }
                                if (LaneLeaves(d, atStart)) { lea.Add(new LcLane { Seg = s, Index = i, Id = lid }); no++; }
                            }
                            lid = lanes[lid].m_nextLane;
                        }
                        inOf[s] = ni; outOf[s] = no;
                    }
                    laneCount[k.Name] += arr.Count;

                    // the links, as the path finder makes them: from each leaving lane T of S2
                    // (the search runs backwards) round the ring of right-hand neighbours to the
                    // arriving lanes of each other piece, and back onto S2 when a U-turn is allowed
                    bool endOrOut = (nodes[n].m_flags & (NetNode.Flags.End | NetNode.Flags.OneWayOut)) != 0;
                    foreach (LcLane T in lea)
                    {
                        ushort s2 = T.Seg;
                        if ((segs[s2].m_flags & dead) != 0) continue;
                        bool uturn = endOrOut;
                        VehicleInfo.VehicleCategory seenCat = VehicleInfo.VehicleCategory.None;
                        List<ushort> targets = new List<ushort>();
                        ushort s1 = segs[s2].GetRightSegment(node);
                        for (int m = 0; m < 8 && s1 != 0 && s1 != s2; m++)
                        {
                            if ((segs[s1].m_flags & dead) == 0)
                            {
                                targets.Add(s1);
                                if ((segs[s1].m_flags & NetSegment.Flags.Blocked) != 0) uturn = true;
                            }
                            if (segs[s1].Info != null)
                                seenCat |= segs[s1].Info.m_vehicleCategories & VehicleInfo.VehicleCategory.RoadTransport;
                            s1 = segs[s1].GetRightSegment(node);
                        }
                        VehicleInfo.VehicleCategory ownCat = segs[s2].Info.m_vehicleCategories & VehicleInfo.VehicleCategory.RoadTransport;
                        if ((seenCat & ownCat) != ownCat) uturn = true;
                        if (uturn) targets.Add(s2);
                        foreach (ushort t1 in targets)
                        {
                            if (k.Angle && LcTurnRefused(node, ref segs[s2], ref segs[t1], nodes)) continue;
                            foreach (LcLane L in arr)
                            {
                                if (L.Seg != t1 || (t1 == s2 && L.Index == T.Index)) continue;
                                L.Links++;
                                T.Links++;
                            }
                        }
                    }

                    string segList = "";
                    foreach (ushort s in here) segList += (segList.Length > 0 ? "," : "") + s;
                    string segsJson = ",\"segs\":[" + segList + "]";

                    foreach (LcLane L in arr)
                        if (L.Links == 0)
                            add(head("stuck", k, n, segsJson + ",\"seg\":" + L.Seg + ",\"lane\":" + L.Index
                                + ",\"prefab\":" + Q(segs[L.Seg].Info.name) + ",\"in\":" + inOf[L.Seg] + ",\"out\":" + outOf[L.Seg]));
                    foreach (LcLane T in lea)
                        if (T.Links == 0 && (segs[T.Seg].m_flags & dead) == 0)
                            add(head("noentry", k, n, segsJson + ",\"seg\":" + T.Seg + ",\"lane\":" + T.Index
                                + ",\"prefab\":" + Q(segs[T.Seg].Info.name) + ",\"in\":" + inOf[T.Seg] + ",\"out\":" + outOf[T.Seg]));

                    // one-way pieces meeting head on, or tail to tail
                    if (here.Count >= 2)
                    {
                        int oneIn = 0, oneOut = 0, other = 0;
                        foreach (ushort s in here)
                        {
                            if (inOf[s] > 0 && outOf[s] == 0) oneIn++;
                            else if (outOf[s] > 0 && inOf[s] == 0) oneOut++;
                            else other++;
                        }
                        if (other == 0 && (oneIn == 0 || oneOut == 0))
                            add(head("headon", k, n, segsJson + ",\"pointing\":" + Q(oneOut == 0 ? "in" : "out")));
                    }

                    // the ring of right-hand neighbours, among the pieces of the same service
                    bool ringOk = true;
                    foreach (ushort s0 in here)
                    {
                        ItemClass.Service svc = segs[s0].Info.GetConnectionClass().m_service;
                        int same = 0;
                        for (int j = 0; j < 8; j++)
                        {
                            ushort o = nodes[n].GetSegment(j);
                            if (o != 0 && segs[o].Info != null && segs[o].Info.GetConnectionClass().m_service == svc) same++;
                        }
                        if (same <= 1) continue;
                        int seen = 1;
                        ushort s = segs[s0].GetRightSegment(node);
                        for (int m = 0; m < 8 && s != 0 && s != s0; m++) { seen++; s = segs[s].GetRightSegment(node); }
                        if (s != s0 || seen != same) { ringOk = false; break; }
                    }
                    if (!ringOk) add(head("ring", k, n, segsJson));

                    // arrows that point nowhere, at a junction
                    if ((nodes[n].m_flags & NetNode.Flags.Junction) != 0)
                        foreach (LcLane L in arr)
                            if (L.Links > 0 && lanes[L.Id].m_firstTarget >= lanes[L.Id].m_lastTarget)
                                add(head("noarrows", k, n, segsJson + ",\"seg\":" + L.Seg + ",\"lane\":" + L.Index
                                    + ",\"arrows\":" + Q(((NetLane.Flags)lanes[L.Id].m_flags).ToString())));

                    // a loose end with the same kind of network close by that it is not joined to
                    if (here.Count == 1 && CountAll(nodes[n]) == 1)
                    {
                        Vector3 p = nodes[n].m_position;
                        ushort own = here[0];
                        ushort far = segs[own].m_startNode == node ? segs[own].m_endNode : segs[own].m_startNode;
                        float best = 1e9f; ushort bestNode = 0, bestSeg = 0; Vector3 bestPos = Vector3.zero;
                        for (int o = 1; o < nodes.Length; o++)
                        {
                            if (o == n || o == far || (nodes[o].m_flags & NetNode.Flags.Created) == 0) continue;
                            Vector3 q = nodes[o].m_position;
                            float dx = q.x - p.x, dz = q.z - p.z;
                            if (Mathf.Abs(dx) > GapReach || Mathf.Abs(dz) > GapReach || Mathf.Abs(q.y - p.y) > GapRise) continue;
                            bool sameKind = false;
                            for (int j = 0; j < 8 && !sameKind; j++)
                            {
                                ushort os = nodes[o].GetSegment(j);
                                if (os != 0 && LcUses(segs[os].Info, k)) sameKind = true;
                            }
                            if (!sameKind) continue;
                            float d = Mathf.Sqrt(dx * dx + dz * dz);
                            if (d < best) { best = d; bestNode = (ushort)o; bestSeg = 0; bestPos = q; }
                        }
                        for (int o = 1; o < segs.Length; o++)
                        {
                            if (o == own || (segs[o].m_flags & NetSegment.Flags.Created) == 0) continue;
                            if (segs[o].m_startNode == node || segs[o].m_endNode == node) continue;
                            Bounds bb = segs[o].m_bounds;
                            bb.Expand(2 * GapReach);
                            if (!bb.Contains(p) || !LcUses(segs[o].Info, k)) continue;
                            Vector3 cp, cd;
                            segs[o].GetClosestPositionAndDirection(p, out cp, out cd);
                            float dx = cp.x - p.x, dz = cp.z - p.z;
                            if (Mathf.Abs(cp.y - p.y) > GapRise) continue;
                            float d = Mathf.Sqrt(dx * dx + dz * dz);
                            if (d < best - 0.5f) { best = d; bestSeg = (ushort)o; bestNode = 0; bestPos = cp; }
                        }
                        if (best <= GapReach)
                            add(head("gap", k, n, segsJson + ",\"dist\":" + F(best) + ",\"nearNode\":" + bestNode
                                + ",\"nearSeg\":" + bestSeg + ",\"nearPos\":" + V(bestPos)));
                    }
                }
            }

            StringBuilder b = new StringBuilder("{\"ok\":true,\"version\":1,\"nodes\":{");
            bool first = true;
            foreach (KeyValuePair<string, int> kv in nodeCount)
            { b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value); first = false; }
            b.Append("},\"arrivingLanes\":{");
            first = true;
            foreach (KeyValuePair<string, int> kv in laneCount)
            { b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value); first = false; }
            b.Append("},\"counts\":{");
            first = true;
            foreach (KeyValuePair<string, int> kv in counts)
            { b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value); first = false; }
            return b.Append("},\"faults\":[").Append(f.ToString()).Append("]}").ToString();
        }

        const float GapReach = 6f;     // how close a loose end must be to count as a missed join, m
        const float GapRise = 4f;      // and how close in height

        static int CountAll(NetNode node)
        {
            int c = 0;
            for (int j = 0; j < 8; j++) if (node.GetSegment(j) != 0) c++;
            return c;
        }

        // ---------------------------------------------------------------- route

        class RouteProbe
        {
            public string Key, Kind, LaneA, LaneB;
            public PathUnit.Position A, B;
            public uint Unit;
            public string Error;
            public byte Flags;
            public bool Done;
        }

        public static void Cmd_route(string[] args, string[] lines, string outPath)
        {
            float maxLen = 20000f, timeout = 120f;
            foreach (string a in args)
            {
                if (a.StartsWith("maxlen=")) maxLen = P(a.Substring(7));
                else if (a.StartsWith("timeout=")) timeout = P(a.Substring(8));
                else { Answer(outPath, Fail("route [maxlen=M] [timeout=S], then lines: key car|train segA laneA offA segB laneB offB")); return; }
            }
            List<RouteProbe> probes = new List<RouteProbe>();
            for (int i = 1; i < lines.Length; i++)
            {
                string line = lines[i].Trim();
                if (line.Length == 0) continue;
                string[] p = line.Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                RouteProbe r = new RouteProbe();
                r.Key = p[0];
                if (p.Length != 8 || LcKindNamed(p[1]) == null) { r.Error = "bad line"; r.Done = true; probes.Add(r); continue; }
                r.Kind = p[1];
                try
                {
                    r.A = new PathUnit.Position { m_segment = ushort.Parse(p[2]), m_offset = byte.Parse(p[4]) };
                    r.B = new PathUnit.Position { m_segment = ushort.Parse(p[5]), m_offset = byte.Parse(p[7]) };
                    r.LaneA = p[3]; r.LaneB = p[6];
                }
                catch (Exception e) { r.Error = "bad line: " + e.Message; r.Done = true; }
                probes.Add(r);
            }
            if (probes.Count > 4000) { Answer(outPath, Fail("at most 4000 routes at a time")); return; }

            bool started = false;
            float t0 = Time.realtimeSinceStartup;
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetSegment[] segs = NetManager.instance.m_segments.m_buffer;
                    Randomizer rnd = new Randomizer(20261206);
                    uint build = SimulationManager.instance.m_currentBuildIndex;
                    foreach (RouteProbe r in probes)
                    {
                        if (r.Done) continue;
                        LcKind k = LcKindNamed(r.Kind);
                        string why = RouteLane(ref r.A, r.LaneA, k, segs);
                        if (why == null) why = RouteLane(ref r.B, r.LaneB, k, segs);
                        if (why != null) { r.Error = why; r.Done = true; continue; }
                        uint unit;
                        // the long overload: stable path (no random costs), not heavy, ignore
                        // nothing, queued like any other path
                        if (!PathManager.instance.CreatePath(out unit, ref rnd, build, r.A, default(PathUnit.Position),
                                r.B, default(PathUnit.Position), k.LaneType, k.Vehicle, k.Category,
                                maxLen, false, false, true, false))
                        { r.Error = "no path unit"; r.Done = true; continue; }
                        r.Unit = unit;
                    }
                }
                catch (Exception e) { Debug.Log("[WellingtonBridge] route: " + e); }
                started = true;
            });

            jobs.Add(new Job { Frames = 1, Step = delegate
            {
                if (!started) return false;
                PathUnit[] units = PathManager.instance.m_pathUnits.m_buffer;
                bool all = true;
                foreach (RouteProbe r in probes)
                {
                    if (r.Done) continue;
                    byte fl = units[r.Unit].m_pathFindFlags;
                    if ((fl & (PathUnit.FLAG_READY | PathUnit.FLAG_FAILED)) != 0) { r.Flags = fl; r.Done = true; }
                    else all = false;
                }
                if (!all && Time.realtimeSinceStartup - t0 < timeout) return false;
                // read the paths and release every unit on the simulation thread
                SimulationManager.instance.AddAction(delegate
                {
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"maxlen\":" + F(maxLen)
                        + ",\"seconds\":" + F(Time.realtimeSinceStartup - t0) + ",\"routes\":[");
                    bool first = true;
                    foreach (RouteProbe r in probes)
                    {
                        if (!first) b.Append(",");
                        first = false;
                        b.Append("{\"key\":").Append(Q(r.Key)).Append(",\"kind\":").Append(Q(r.Kind));
                        if (r.Error != null) b.Append(",\"error\":").Append(Q(r.Error));
                        else if (!r.Done) b.Append(",\"error\":\"timed out\"");
                        else
                        {
                            bool found = (r.Flags & PathUnit.FLAG_READY) != 0;
                            b.Append(",\"found\":").Append(found ? "true" : "false");
                            if (found) AppendPath(b, r.Unit);
                        }
                        b.Append("}");
                        if (r.Unit != 0) PathManager.instance.ReleasePath(r.Unit);
                    }
                    Answer(outPath, b.Append("]}").ToString());
                });
                return true;
            }});
        }

        // Sets the position's lane from the line's lane field: a number is the lane's index in its
        // piece; "f" or "b" is the first lane of the kind that really runs start to end ("f") or
        // end to start ("b"), after the segment's Invert flag. Answers an error or null.
        static string RouteLane(ref PathUnit.Position p, string lane, LcKind k, NetSegment[] segs)
        {
            if (p.m_segment == 0 || p.m_segment >= segs.Length || (segs[p.m_segment].m_flags & NetSegment.Flags.Created) == 0)
                return "no segment " + p.m_segment;
            NetInfo info = segs[p.m_segment].Info;
            if (info == null || info.m_lanes == null) return "segment " + p.m_segment + " has no lanes";
            if (lane == "f" || lane == "b")
            {
                NetInfo.Direction want = lane == "f" ? NetInfo.Direction.Forward : NetInfo.Direction.Backward;
                for (int i = 0; i < info.m_lanes.Length; i++)
                {
                    NetInfo.Lane L = info.m_lanes[i];
                    if (L.CheckType(k.LaneType, k.Vehicle, k.Category) && (LaneRealDir(L, ref segs[p.m_segment]) & want) != 0)
                    { p.m_lane = (byte)i; return null; }
                }
                return "segment " + p.m_segment + " has no " + k.Name + " lane running " + (lane == "f" ? "start to end" : "end to start");
            }
            int idx;
            if (!int.TryParse(lane, out idx) || idx < 0 || idx >= info.m_lanes.Length) return "segment " + p.m_segment + " has no lane " + lane;
            p.m_lane = (byte)idx;
            return null;
        }

        // the path's length and the segments it runs along, in order
        static void AppendPath(StringBuilder b, uint unit)
        {
            PathUnit[] units = PathManager.instance.m_pathUnits.m_buffer;
            b.Append(",\"length\":").Append(F(units[unit].m_length)).Append(",\"segs\":[");
            uint u = unit;
            int count = 0;
            ushort last = 0;
            for (int guard = 0; u != 0 && guard < 4096; guard++)
            {
                int n = units[u].m_positionCount;
                for (int i = 0; i < n; i++)
                {
                    PathUnit.Position pos;
                    if (!units[u].GetPosition(i, out pos)) break;
                    if (pos.m_segment == last) continue;
                    if (count > 0) b.Append(",");
                    b.Append(pos.m_segment);
                    last = pos.m_segment;
                    count++;
                }
                u = units[u].m_nextPathUnit;
            }
            b.Append("]");
        }
    }
}
