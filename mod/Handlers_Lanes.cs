// lanes: which car lanes join which at every node, worked out the way the game's path finder
// does it. Read-only. See Handlers.cs for how commands arrive, and
// review/game_rules/opp_lanes.md for where the rules come from.
//
//   lanes        every node and every road segment, with the links between their car lanes
//
// The game keeps no table of lane-to-lane links. Its path finder (PathFind.ProcessItemMain and
// ProcessItemCosts) works them out each time it reaches a node, and this command copies that:
//   - At node N, a lane L of segment S1 that arrives at N may go on to any lane T of another
//     segment S2 at N that leaves N, if both are car lanes and S2 is not Collapsed, PathFailed
//     or Flooded. Arriving or leaving is read from the lane's m_finalDirection (which already
//     has the map's left-hand traffic in it), turned round when the segment has Invert.
//   - The segments at N are visited by walking the ring of right-hand neighbours
//     (NetSegment.GetRightSegment) from S2, so a node whose ring is broken loses links. Each
//     node says whether its ring visits every segment of the same service (a dead end, with
//     no neighbour, counts as whole).
//   - A U-turn back onto the same segment is allowed only when the node is End or OneWayOut,
//     when the other segments lack a kind of road traffic the segment has, or when a lane it
//     links to on another segment is Blocked (flooded). It never goes into the same lane.
//   - Lane arrows only add cost. A link is "preferred" when the game's own target index for it
//     falls inside the arriving lane's m_firstTarget to m_lastTarget range, which is what the
//     arrows show. Every link is drivable either way.
// Car lanes are those NetInfo.Lane.CheckType accepts for a private car (Vehicle lanes, Car
// vehicles, PassengerCar category), so bus-only lanes and roads are left out.
//
// The answer, written by game.py lanes to shots/lanes.json:
//   segments: id, prefab, a (start node), b (end node), flags (number and names), and lanes:
//             each car lane as {i: index in the piece, dir: "f" (a to b), "b" (b to a) or "fb",
//             arrows: NetLane flags, first, last}
//   nodes:    id, pos, flags (number and names), problems (the game's notification flags, such
//             as RoadNotConnected), segs (the segments at the node), ringOk, and links: each as
//             [arriving segment, its lane index, leaving segment, its lane index, preferred 0/1]
//
// It reads the buffers inside a simulation action, so the copy is consistent while the game
// runs. Run it at least one simulation step after a build, when the game has worked out the
// node flags and lanes.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const NetInfo.LaneType LaneCarType = NetInfo.LaneType.Vehicle;
        const VehicleInfo.VehicleType LaneCarVehicle = VehicleInfo.VehicleType.Car;
        const VehicleInfo.VehicleCategory LaneCarCategory = VehicleInfo.VehicleCategory.PassengerCar;

        static bool LaneIsCar(NetInfo.Lane lane)
        {
            return lane.CheckType(LaneCarType, LaneCarVehicle, LaneCarCategory);
        }

        // the direction a lane really runs along its segment, after the segment's Invert flag
        static NetInfo.Direction LaneRealDir(NetInfo.Lane lane, ref NetSegment seg)
        {
            NetInfo.Direction d = lane.m_finalDirection & NetInfo.Direction.Both;
            return (seg.m_flags & NetSegment.Flags.Invert) != 0 ? NetInfo.InvertDirection(d) : d;
        }

        // Forward runs start to end: a lane arrives at the end node going Forward and at the
        // start node going Backward.
        static bool LaneArrives(NetInfo.Direction real, bool atStart)
        {
            return (real & (atStart ? NetInfo.Direction.Backward : NetInfo.Direction.Forward)) != 0;
        }

        static bool LaneLeaves(NetInfo.Direction real, bool atStart)
        {
            return (real & (atStart ? NetInfo.Direction.Forward : NetInfo.Direction.Backward)) != 0;
        }

        public static void Cmd_lanes(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, LanesJson()); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string LanesJson()
        {
            NetManager nm = NetManager.instance;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            NetSegment[] segs = nm.m_segments.m_buffer;
            NetLane[] lanes = nm.m_lanes.m_buffer;
            const NetSegment.Flags dead = NetSegment.Flags.Collapsed | NetSegment.Flags.PathFailed | NetSegment.Flags.Flooded;

            StringBuilder b = new StringBuilder("{\"ok\":true,\"version\":1,\"segments\":[");
            bool first = true;
            for (int i = 1; i < segs.Length; i++)
            {
                if ((segs[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo info = segs[i].Info;
                if (info == null || info.m_lanes == null) continue;
                StringBuilder lb = new StringBuilder();
                uint lid = segs[i].m_lanes;
                for (int k = 0; k < info.m_lanes.Length && lid != 0; k++)
                {
                    NetInfo.Lane L = info.m_lanes[k];
                    if (LaneIsCar(L))
                    {
                        NetInfo.Direction d = LaneRealDir(L, ref segs[i]);
                        string ds = d == NetInfo.Direction.Both ? "fb" : (d & NetInfo.Direction.Forward) != 0 ? "f"
                                  : (d & NetInfo.Direction.Backward) != 0 ? "b" : "";
                        if (lb.Length > 0) lb.Append(",");
                        lb.Append("{\"i\":").Append(k).Append(",\"dir\":").Append(Q(ds))
                          .Append(",\"arrows\":").Append(lanes[lid].m_flags)
                          .Append(",\"first\":").Append(lanes[lid].m_firstTarget)
                          .Append(",\"last\":").Append(lanes[lid].m_lastTarget).Append("}");
                    }
                    lid = lanes[lid].m_nextLane;
                }
                if (lb.Length == 0) continue;     // no car lanes: rail, paths, bus-only roads
                if (!first) b.Append(",");
                first = false;
                b.Append("{\"id\":").Append(i)
                 .Append(",\"prefab\":").Append(Q(info.name))
                 .Append(",\"a\":").Append(segs[i].m_startNode)
                 .Append(",\"b\":").Append(segs[i].m_endNode)
                 .Append(",\"flags\":").Append((long)segs[i].m_flags)
                 .Append(",\"flagNames\":").Append(Q(segs[i].m_flags.ToString()))
                 .Append(",\"dead\":").Append((segs[i].m_flags & dead) != 0 ? 1 : 0)
                 .Append(",\"lanes\":[").Append(lb.ToString()).Append("]}");
            }

            b.Append("],\"nodes\":[");
            first = true;
            for (int n = 1; n < nodes.Length; n++)
            {
                if ((nodes[n].m_flags & NetNode.Flags.Created) == 0) continue;
                ushort node = (ushort)n;
                List<ushort> here = new List<ushort>();
                bool anyCar = false;
                for (int k = 0; k < 8; k++)
                {
                    ushort s = nodes[n].GetSegment(k);
                    if (s == 0) continue;
                    here.Add(s);
                    NetInfo si = segs[s].Info;
                    if (si != null && si.m_lanes != null)
                        foreach (NetInfo.Lane L in si.m_lanes) if (LaneIsCar(L)) { anyCar = true; break; }
                }
                if (!anyCar) continue;

                // does the ring of right-hand neighbours visit every segment? The game builds the
                // ring (NetSegment.UpdateStartSegments) only from segments of the same service, so
                // a road's ring leaves out paths and other networks at the node, and a segment
                // with no neighbour of its service has 0, which is right for a dead end.
                bool ringOk = true;
                foreach (ushort s0 in here)
                {
                    NetInfo i0 = segs[s0].Info;
                    if (i0 == null) continue;
                    ItemClass.Service svc = i0.GetConnectionClass().m_service;
                    int same = 0;
                    foreach (ushort o in here)
                        if (segs[o].Info != null && segs[o].Info.GetConnectionClass().m_service == svc) same++;
                    if (same <= 1) continue;
                    int seen = 1;
                    ushort s = segs[s0].GetRightSegment(node);
                    for (int m = 0; m < 8 && s != 0 && s != s0; m++) { seen++; s = segs[s].GetRightSegment(node); }
                    if (s != s0 || seen != same) { ringOk = false; break; }
                }

                StringBuilder links = new StringBuilder();
                bool endOrOut = (nodes[n].m_flags & (NetNode.Flags.End | NetNode.Flags.OneWayOut)) != 0;
                // for each leaving car lane T of S2, as the path finder does from its far side
                foreach (ushort s2 in here)
                {
                    NetInfo i2 = segs[s2].Info;
                    if (i2 == null || i2.m_lanes == null || (segs[s2].m_flags & dead) != 0) continue;
                    bool atStart2 = segs[s2].m_startNode == node;
                    for (int t = 0; t < i2.m_lanes.Length; t++)
                    {
                        NetInfo.Lane T = i2.m_lanes[t];
                        if (!LaneIsCar(T) || !LaneLeaves(LaneRealDir(T, ref segs[s2]), atStart2)) continue;
                        int target = (T.m_finalDirection & NetInfo.Direction.Forward) == 0
                            ? T.m_similarLaneCount - T.m_similarLaneIndex - 1 : T.m_similarLaneIndex;
                        bool uturn = endOrOut;
                        VehicleInfo.VehicleCategory seenCat = VehicleInfo.VehicleCategory.None;
                        ushort s1 = segs[s2].GetRightSegment(node);
                        for (int m = 0; m < 8 && s1 != 0 && s1 != s2; m++)
                        {
                            // the game also allows the U-turn when a neighbour it links to is
                            // Blocked (a flooded road), as ProcessItemCosts then returns true
                            if (LinkFrom(links, node, s1, ref segs[s1], s2, t, ref target, segs, lanes, dead)
                                && (segs[s1].m_flags & NetSegment.Flags.Blocked) != 0) uturn = true;
                            if (segs[s1].Info != null)
                                seenCat |= segs[s1].Info.m_vehicleCategories & VehicleInfo.VehicleCategory.RoadTransport;
                            s1 = segs[s1].GetRightSegment(node);
                        }
                        VehicleInfo.VehicleCategory ownCat = i2.m_vehicleCategories & VehicleInfo.VehicleCategory.RoadTransport;
                        if ((seenCat & ownCat) != ownCat) uturn = true;
                        if (uturn) LinkFrom(links, node, s2, ref segs[s2], s2, t, ref target, segs, lanes, dead);
                    }
                }

                Vector3 p = nodes[n].m_position;
                if (!first) b.Append(",");
                first = false;
                b.Append("{\"id\":").Append(n)
                 .Append(",\"pos\":").Append(V(p))
                 .Append(",\"flags\":").Append((long)nodes[n].flags)
                 .Append(",\"flagNames\":").Append(Q(nodes[n].m_flags.ToString()))
                 .Append(",\"problems\":").Append(Q(nodes[n].m_problems.m_Problems1.ToString()
                     + ((ulong)nodes[n].m_problems.m_Problems2 != 0UL ? ", " + nodes[n].m_problems.m_Problems2.ToString() : "")))
                 .Append(",\"segs\":[");
                for (int k = 0; k < here.Count; k++) { if (k > 0) b.Append(","); b.Append(here[k]); }
                b.Append("],\"ringOk\":").Append(ringOk ? "true" : "false")
                 .Append(",\"links\":[").Append(links.ToString()).Append("]}");
            }
            return b.Append("]}").ToString();
        }

        // One target segment S1 in ProcessItemCosts: every car lane of S1 that arrives at the
        // node links to lane t of S2. The target index moves on by S1's car lanes that leave the
        // node, after the whole segment, as the game does.
        static bool LinkFrom(StringBuilder links, ushort node, ushort s1, ref NetSegment seg1, ushort s2, int t,
                             ref int target, NetSegment[] segs, NetLane[] lanes, NetSegment.Flags dead)
        {
            NetInfo i1 = seg1.Info;
            if (i1 == null || i1.m_lanes == null || (seg1.m_flags & dead) != 0) return false;
            bool any = false;
            bool atStart1 = seg1.m_startNode == node;
            int next = target;
            uint lid = seg1.m_lanes;
            for (int k = 0; k < i1.m_lanes.Length && lid != 0; k++)
            {
                NetInfo.Lane L = i1.m_lanes[k];
                if (LaneIsCar(L))
                {
                    NetInfo.Direction d = LaneRealDir(L, ref seg1);
                    if (LaneArrives(d, atStart1))
                    {
                        if (s1 != s2 || k != t)
                        {
                            any = true;
                            bool pref = target >= lanes[lid].m_firstTarget && target < lanes[lid].m_lastTarget;
                            if (links.Length > 0) links.Append(",");
                            links.Append("[").Append(s1).Append(",").Append(k).Append(",")
                                 .Append(s2).Append(",").Append(t).Append(",").Append(pref ? 1 : 0).Append("]");
                        }
                    }
                    else next++;
                }
                lid = lanes[lid].m_nextLane;
            }
            target = next;
            return any;
        }
    }
}
