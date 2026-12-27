// outside: outside connections, where motorways and railways leave the map. See Handlers.cs
// for how commands arrive.
//
//   outside list                  every outside connection the game has: the Outside nodes,
//                                 their connection buildings and which way traffic can use
//                                 them, and the game's count per kind of connection
//   outside plan [gap] [options] [ids...]
//                                 what connect would do, changing nothing
//   outside connect [gap] [options] [ids...]
//                                 extend each end straight out past the map edge and make it an
//                                 outside connection
//
// Options, as words among the other arguments:
//   nospread   leave crowded carriageway pairs where they meet the edge (see below)
//   noforce    don't make a connection building the game refused (see below)
//   keep       keep the new pieces of an end that still has no connection building at the end,
//              instead of taking them away again
//
// Without node ids, plan and connect find the ends themselves: nodes with one segment, within
// gap metres of the map edge (200 if not given), on a motorway or railway piece (Highway, Two
// Lane Highway, Four Lane Highway, Asymmetric Highway, HighwayRamp, Train Track, and the UK
// Road Project's motorway pieces, whose names contain UKR-MW, each in its ground, elevated and
// bridge versions). With node ids, any piece is allowed, so a main road can be connected too.
// A gap is a number with a decimal point or an "m" at the end ("200m"), so it can't be mistaken
// for a node id.
//
// How the game makes an outside connection, read from its own code (NetTool.MakeControlPoint,
// NetTool.CreateNode, NetNode.CalculateNode, NetNode.UpdateBuilding, RoadBaseAI and
// TrainTrackBaseAI):
//   - When the road tool's point comes within 3 half widths of the map edge (8640 m from the
//     middle), the tool moves it out to 8640 + 0.8 half widths, just past the edge, clamps the
//     other coordinate to within a half width of the corner, and marks the point as outside.
//   - It makes the node there with NetManager.CreateNode like any other, then sets
//     NetNode.Flags.Outside on it. Nothing else marks a node as outside.
//   - NetNode.CalculateNode leaves an Outside node without End, Middle, Bend or Junction, and
//     asks the piece's AI for a node building. RoadBaseAI, RoadBridgeAI, TrainTrackBaseAI and
//     TrainTrackBridgeAI give their m_outsideConnection building (2 m below the node) to an
//     Outside node. Tunnel and slope pieces give none, so they cannot connect.
//   - NetNode.UpdateBuilding makes that building, unless something else overlaps the spot
//     (NetNode.TestNodeBuilding). The building's OutsideConnectionAI adds it to
//     BuildingManager's list of outside connections, which is what traffic, trade and train
//     lines use.
//   - The AI's UpdateNode then marks the building Incoming (0x40) and/or Outgoing (0x80) from
//     which way the lanes at the node run, so a one-way carriageway gives a one-way connection.
//   - The road tool refuses more than 4 incoming or 4 outgoing connections of one service and
//     sub-service (BuildingManager.MAX_OUTSIDE_CONNECTIONS, checked in RoadAI.GetInfo and
//     TrainTrackAI.GetInfo). This command doesn't stop at 4, but reports the counts.
// The tool's checks for overlapping pieces don't run here, so plan and connect mark an end
// "crowded" when its outer end comes closer to another's than their half widths together.
//
// Connect does what the tool does: new nodes along the straight line out from the end, with
// the end's own piece and invert flag and the same direction of travel, the last one just past
// the edge with Outside set. Then it updates the nodes again once the building exists, so the
// Incoming and Outgoing flags are set, and answers with what was made.
//
// The last segment, the one touching the outside node, is the piece's connected version, as the
// road tool makes it (RoadAI.GetInfo and TrainTrackAI.GetInfo give m_connectedInfo, or
// m_connectedElevatedInfo when the end is raised, to a segment with an outside end). The
// building comes from that piece: "Train Track" has no m_outsideConnection of its own, but its
// connected piece "Train Connection Track" should have (the netinfo dump shows "Warehouse Train
// Track" connecting through a "Train Connection" building), and "Highway" connects through
// "Highway Connection". Elevated and bridge pieces are traced back to the ground piece whose
// m_elevatedInfo or m_bridgeInfo they are, since their AI (RoadBridgeAI, TrainTrackBridgeAI) has
// no connected piece of its own. A piece with no connected version (the UK Road Project's
// motorways, for one) is used as it is, if it has a building itself.
//
// Two problems near the edge, and what connect does about them:
//   - A motorway's two carriageways reach the edge 4 to 15 m apart, so their last segments lie
//     on top of each other. Unless "nospread", each crowded pair on the same edge is pushed
//     apart along the edge, about their midpoint and in the order they arrive in, until the
//     two connected pieces just clear each other (their half widths together plus 2 m), if
//     that moves neither by more than 30 m. Each carriageway keeps its own connection.
//   - NetNode.UpdateBuilding only makes the connection building when nothing overlaps where it
//     goes (NetNode.TestNodeBuilding), and two carriageways side by side still overlap there.
//     Unless "noforce", connect makes any building the game refused itself, the way
//     UpdateBuilding would (BuildingManager.CreateBuilding has no overlap test), so each
//     carriageway gets its own connection. The game keeps a building it already has when it
//     updates the node, and releasing the node releases it, so undo still cleans up.
//     Connection buildings are spawn points, so two that overlap still work; they just look odd
//     from close up.
//   - An end that has no building at the end of all this is taken away again (unless "keep"),
//     so no dead Outside node is left in the network.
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
        const float OutsideEdge = 8640f;     // half the map's width, where the buildable area ends
        const float OutsideStep = 90f;       // longest new segment, about what the road tool makes
        const float OutsideMaxRun = 400f;    // longest extension allowed

        static readonly string[] OutsidePieces = {
            "Highway", "Two Lane Highway", "Four Lane Highway", "Asymmetric Highway", "HighwayRamp", "Train Track" };

        static bool OutsideAutoPiece(string name)
        {
            if (name == null || name.IndexOf("Tunnel") >= 0 || name.IndexOf("Slope") >= 0) return false;
            if (name.IndexOf("UKR-MW") >= 0) return true;
            string b = name;
            if (b.EndsWith(" Elevated")) b = b.Substring(0, b.Length - 9);
            else if (b.EndsWith(" Bridge")) b = b.Substring(0, b.Length - 7);
            else if (b.EndsWith("Elevated")) b = b.Substring(0, b.Length - 8);   // HighwayRampElevated
            return Array.IndexOf(OutsidePieces, b) >= 0;
        }

        static ushort OnlySegment(ref NetNode n)
        {
            for (int k = 0; k < 8; k++) { ushort s = n.GetSegment(k); if (s != 0) return s; }
            return 0;
        }

        // the building the piece's AI would give this node if it were Outside, or null
        static BuildingInfo OutsideBuildingFor(NetInfo info, NetNode node)
        {
            if (info == null || info.m_netAI == null) return null;
            node.m_flags |= NetNode.Flags.Outside;
            BuildingInfo b = null;
            float h;
            try { info.m_netAI.GetNodeBuilding(0, ref node, out b, out h); } catch { b = null; }
            return b;
        }

        // the piece the road tool would use for a segment that touches an outside node: the
        // connected version of info's ground piece, or info itself when it has none
        static NetInfo ConnectedInfoFor(NetInfo info, bool elevated)
        {
            if (info == null) return null;
            int n = PrefabCollection<NetInfo>.PrefabCount();
            for (uint i = 0; i < n; i++)
            {
                NetInfo c = PrefabCollection<NetInfo>.GetPrefab(i);
                if (c == null) continue;
                RoadAI r = c.m_netAI as RoadAI;
                if (r != null && (c == info || r.m_elevatedInfo == info || r.m_bridgeInfo == info))
                {
                    NetInfo k = elevated && r.m_connectedElevatedInfo != null ? r.m_connectedElevatedInfo : r.m_connectedInfo;
                    return k != null ? k : info;
                }
                TrainTrackAI t = c.m_netAI as TrainTrackAI;
                if (t != null && (c == info || t.m_elevatedInfo == info || t.m_bridgeInfo == info))
                {
                    NetInfo k = elevated && t.m_connectedElevatedInfo != null ? t.m_connectedElevatedInfo : t.m_connectedInfo;
                    return k != null ? k : info;
                }
            }
            return info;
        }

        class OutsidePlan
        {
            public ushort Node, Segment;
            public NetInfo Info;      // the end's own piece, for the segments on the way out
            public NetInfo Last;      // the piece for the segment touching the outside node
            public BuildingInfo Building;
            public Vector3 From, To, Dir;
            public float Run, Offset, Clamped, Spread;
            public bool Invert, NodeIsStart;
            public string Why;   // why it can't be done, or null
            public string Crowded;   // another connection's outer end too close to this one, or null
        }

        // plan the extension from one end node
        static OutsidePlan PlanOutside(ushort id)
        {
            NetManager nm = NetManager.instance;
            OutsidePlan p = new OutsidePlan();
            p.Node = id;
            NetNode n = nm.m_nodes.m_buffer[id];
            if ((n.m_flags & NetNode.Flags.Created) == 0) { p.Why = "no such node"; return p; }
            if ((n.m_flags & NetNode.Flags.Outside) != 0) { p.Why = "already an outside connection"; return p; }
            if (n.CountSegments() != 1) { p.Why = "has " + n.CountSegments() + " segments, not one"; return p; }
            p.Segment = OnlySegment(ref n);
            NetSegment s = nm.m_segments.m_buffer[p.Segment];
            p.Info = s.Info;
            p.Invert = (s.m_flags & NetSegment.Flags.Invert) != 0;
            p.NodeIsStart = s.m_startNode == id;
            p.From = n.m_position;
            if ((n.m_flags & NetNode.Flags.Underground) != 0) { p.Why = "underground"; return p; }
            // keep the end's height above the ground: none for a ground piece
            p.Offset = (n.m_flags & NetNode.Flags.OnGround) != 0 ? 0f : p.From.y - Ground(p.From.x, p.From.z);
            // the connected piece carries the building; fall back on the end's own piece
            NetInfo connected = ConnectedInfoFor(p.Info, p.Offset > 0.1f);
            p.Building = OutsideBuildingFor(connected, n);
            p.Last = connected;
            if (p.Building == null && connected != p.Info) { p.Building = OutsideBuildingFor(p.Info, n); p.Last = p.Info; }
            if (p.Building == null)
            {
                p.Why = "neither the piece " + (p.Info != null ? p.Info.name : "?") + " nor its connected piece "
                    + (connected != null ? connected.name : "?") + " has an outside connection building";
                return p;
            }
            // the segment's direction at this node points into the segment, so outwards is the opposite
            Vector3 d = -(p.NodeIsStart ? s.m_startDirection : s.m_endDirection);
            d.y = 0;
            if (d.sqrMagnitude < 1e-6f) { p.Why = "segment has no direction at this node"; return p; }
            d.Normalize();
            p.Dir = d;
            float hw = p.Info.m_halfWidth;
            float edge = OutsideEdge + 0.8f * hw;
            float t = float.MaxValue;
            if (d.x > 1e-4f) t = Mathf.Min(t, (edge - p.From.x) / d.x);
            if (d.x < -1e-4f) t = Mathf.Min(t, (-edge - p.From.x) / d.x);
            if (d.z > 1e-4f) t = Mathf.Min(t, (edge - p.From.z) / d.z);
            if (d.z < -1e-4f) t = Mathf.Min(t, (-edge - p.From.z) / d.z);
            if (t <= 0 || t > OutsideMaxRun)
            { p.Why = "the line out from the end meets the edge " + (t > 1e6f ? "never" : Mathf.RoundToInt(t) + " m away"); return p; }
            Vector3 to = p.From + d * t;
            // the road tool keeps the outer node a half width inside the corner on the other axis
            float lim = OutsideEdge - hw;
            Vector3 c = to;
            if (Mathf.Abs(to.x) >= edge - 0.01f) c.z = Mathf.Clamp(to.z, -lim, lim);
            else c.x = Mathf.Clamp(to.x, -lim, lim);
            p.Clamped = Vector3.Distance(c, to);
            to = c;
            p.Run = Vector3.Distance(new Vector3(p.From.x, 0, p.From.z), new Vector3(to.x, 0, to.z));
            to.y = Ground(to.x, to.z) + p.Offset;
            p.To = to;
            return p;
        }

        // the ends to work on: the ids given, or every suitable dead end near the edge
        static bool HasOption(string[] args, string word)
        {
            for (int i = 1; i < args.Length; i++) if (string.Equals(args[i], word, StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        static readonly string[] OutsideOptions = { "nospread", "noforce", "keep" };

        static List<OutsidePlan> OutsidePlans(string[] args, out float gap)
        {
            gap = 200f;
            bool spread = !HasOption(args, "nospread");
            List<ushort> ids = new List<ushort>();
            for (int i = 1; i < args.Length; i++)
            {
                string a = args[i];
                if (Array.IndexOf(OutsideOptions, a.ToLowerInvariant()) >= 0) continue;
                if (a.EndsWith("m")) gap = P(a.Substring(0, a.Length - 1));
                else if (a.IndexOf('.') >= 0) gap = P(a);
                else ids.Add(ushort.Parse(a, Inv));
            }
            List<OutsidePlan> plans = new List<OutsidePlan>();
            if (ids.Count > 0)
            {
                foreach (ushort id in ids) plans.Add(PlanOutside(id));
                if (spread) SpreadCrowded(plans);
                MarkCrowded(plans);
                return plans;
            }
            NetManager nm = NetManager.instance;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            for (int i = 1; i < nodes.Length; i++)
            {
                NetNode.Flags f = nodes[i].m_flags;
                if ((f & NetNode.Flags.Created) == 0 || (f & NetNode.Flags.Outside) != 0) continue;
                if (nodes[i].CountSegments() != 1) continue;
                Vector3 pos = nodes[i].m_position;
                if (OutsideEdge - Mathf.Max(Mathf.Abs(pos.x), Mathf.Abs(pos.z)) > gap) continue;
                NetInfo info = nm.m_segments.m_buffer[OnlySegment(ref nodes[i])].Info;
                if (info == null || !OutsideAutoPiece(info.name)) continue;
                plans.Add(PlanOutside((ushort)i));
            }
            if (spread) SpreadCrowded(plans);
            MarkCrowded(plans);
            return plans;
        }

        const float SpreadMargin = 2f;    // clear space left between two spread connected pieces
        const float SpreadMax = 30f;      // furthest an outer end may be moved along the edge

        // which edge a point past the map edge is on: 0 east, 1 west, 2 north, 3 south
        static int EdgeOf(Vector3 v)
        {
            if (Mathf.Abs(v.x) >= Mathf.Abs(v.z)) return v.x > 0 ? 0 : 1;
            return v.z > 0 ? 2 : 3;
        }

        // Push each crowded pair on the same edge apart along the edge, about their midpoint and
        // in the order the two ends arrive in, so their connected pieces just clear each other.
        static void SpreadCrowded(List<OutsidePlan> plans)
        {
            for (int i = 0; i < plans.Count; i++)
                for (int j = i + 1; j < plans.Count; j++)
                {
                    OutsidePlan p = plans[i], q = plans[j];
                    if (p.Why != null || q.Why != null) continue;
                    int edge = EdgeOf(p.To);
                    if (edge != EdgeOf(q.To)) continue;
                    bool alongZ = edge < 2;   // on the east or west edge the outer ends move in z
                    float need = p.Last.m_halfWidth + q.Last.m_halfWidth + SpreadMargin;
                    float ap = alongZ ? p.To.z : p.To.x, aq = alongZ ? q.To.z : q.To.x;
                    if (Mathf.Abs(ap - aq) >= need) continue;
                    // keep the order the carriageways have where they end, so the lines don't cross
                    float fp = alongZ ? p.From.z : p.From.x, fq = alongZ ? q.From.z : q.From.x;
                    float sign = Mathf.Abs(fp - fq) > 0.5f ? Mathf.Sign(fp - fq) : (ap != aq ? Mathf.Sign(ap - aq) : 1f);
                    float mid = (ap + aq) / 2;
                    float np = mid + sign * need / 2, nq = mid - sign * need / 2;
                    float limP = OutsideEdge - p.Last.m_halfWidth, limQ = OutsideEdge - q.Last.m_halfWidth;
                    np = Mathf.Clamp(np, -limP, limP);
                    nq = Mathf.Clamp(nq, -limQ, limQ);
                    if (Mathf.Abs(np - ap) > SpreadMax || Mathf.Abs(nq - aq) > SpreadMax) continue;
                    MoveOuterEnd(p, np, alongZ);
                    MoveOuterEnd(q, nq, alongZ);
                }
        }

        static void MoveOuterEnd(OutsidePlan p, float along, bool alongZ)
        {
            Vector3 to = p.To;
            float was = alongZ ? to.z : to.x;
            if (alongZ) to.z = along; else to.x = along;
            to.y = Ground(to.x, to.z) + p.Offset;
            p.Spread += Mathf.Abs(along - was);
            p.To = to;
            p.Run = Vector3.Distance(new Vector3(p.From.x, 0, p.From.z), new Vector3(to.x, 0, to.z));
        }

        // Two connections whose outer ends are closer than their half widths added together
        // overlap at the edge, and the game may then refuse one of the connection buildings
        // (NetNode.TestNodeBuilding). Say so, but still make them.
        static void MarkCrowded(List<OutsidePlan> plans)
        {
            for (int i = 0; i < plans.Count; i++)
                for (int j = i + 1; j < plans.Count; j++)
                {
                    OutsidePlan p = plans[i], q = plans[j];
                    if (p.Why != null || q.Why != null) continue;
                    float d = Vector2.Distance(new Vector2(p.To.x, p.To.z), new Vector2(q.To.x, q.To.z));
                    if (d >= p.Last.m_halfWidth + q.Last.m_halfWidth) continue;
                    string w = " m from node ";
                    string tail = "'s, closer than the two pieces' half widths added together";
                    p.Crowded = (p.Crowded != null ? p.Crowded + "; " : "") + "outer end " + F(d) + w + q.Node + tail;
                    q.Crowded = (q.Crowded != null ? q.Crowded + "; " : "") + "outer end " + F(d) + w + p.Node + tail;
                }
        }

        static string OutsidePlanJson(OutsidePlan p)
        {
            StringBuilder b = new StringBuilder("{\"node\":").Append(p.Node);
            if (p.Info != null) b.Append(",\"piece\":").Append(Q(p.Info.name));
            b.Append(",\"from\":").Append(V(p.From));
            if (p.Why != null) return b.Append(",\"skip\":").Append(Q(p.Why)).Append("}").ToString();
            return b.Append(",\"to\":").Append(V(p.To))
                .Append(",\"run\":").Append(F(p.Run))
                .Append(",\"clamped\":").Append(F(p.Clamped))
                .Append(",\"heightAboveGround\":").Append(F(p.Offset))
                .Append(",\"invert\":").Append(p.Invert ? "true" : "false")
                .Append(",\"lastPiece\":").Append(Q(p.Last.name))
                .Append(",\"spread\":").Append(F(p.Spread))
                .Append(",\"building\":").Append(Q(p.Building.name))
                .Append(p.Crowded != null ? ",\"crowded\":" + Q(p.Crowded) : "")
                .Append("}").ToString();
        }

        // the game's count of incoming and outgoing connections for each kind of connection building
        static string OutsideCounts()
        {
            BuildingManager bm = BuildingManager.instance;
            FastList<ushort> list = bm.GetOutsideConnections();
            Dictionary<string, bool> seen = new Dictionary<string, bool>();
            StringBuilder b = new StringBuilder("[");
            for (int i = 0; i < list.m_size; i++)
            {
                BuildingInfo info = bm.m_buildings.m_buffer[list.m_buffer[i]].Info;
                if (info == null || info.m_class == null) continue;
                string key = info.m_class.m_service + "/" + info.m_class.m_subService;
                if (seen.ContainsKey(key)) continue;
                seen[key] = true;
                int outgoing, incoming;
                // the game's names are the wrong way round: the first count is of Outgoing buildings
                bm.CalculateOutsideConnectionCount(info.m_class.m_service, info.m_class.m_subService, out outgoing, out incoming);
                if (b.Length > 1) b.Append(",");
                b.Append("{\"kind\":").Append(Q(key)).Append(",\"incoming\":").Append(incoming)
                 .Append(",\"outgoing\":").Append(outgoing).Append(",\"toolLimit\":4}");
            }
            return b.Append("]").ToString();
        }

        static string OutsideList()
        {
            NetManager nm = NetManager.instance;
            BuildingManager bm = BuildingManager.instance;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":[");
            bool first = true;
            for (int i = 1; i < nodes.Length; i++)
            {
                if ((nodes[i].m_flags & NetNode.Flags.Created) == 0 || (nodes[i].m_flags & NetNode.Flags.Outside) == 0) continue;
                if (!first) b.Append(",");
                first = false;
                NetInfo info = nodes[i].Info;
                ushort bid = nodes[i].m_building;
                Building.Flags bf = bid != 0 ? bm.m_buildings.m_buffer[bid].m_flags : Building.Flags.None;
                BuildingInfo binfo = bid != 0 ? bm.m_buildings.m_buffer[bid].Info : null;
                ushort seg = OnlySegment(ref nodes[i]);
                b.Append("{\"id\":").Append(i)
                 .Append(",\"prefab\":").Append(Q(info != null ? info.name : null))
                 .Append(",\"segmentPrefab\":").Append(Q(seg != 0 && nm.m_segments.m_buffer[seg].Info != null ? nm.m_segments.m_buffer[seg].Info.name : null))
                 .Append(",\"pos\":").Append(V(nodes[i].m_position))
                 .Append(",\"segments\":").Append(nodes[i].CountSegments())
                 .Append(",\"flags\":").Append(Q(nodes[i].m_flags.ToString()))
                 .Append(",\"building\":").Append(bid)
                 .Append(",\"buildingPrefab\":").Append(Q(binfo != null ? binfo.name : null))
                 .Append(",\"incoming\":").Append((bf & Building.Flags.Incoming) != 0 ? "true" : "false")
                 .Append(",\"outgoing\":").Append((bf & Building.Flags.Outgoing) != 0 ? "true" : "false")
                 .Append("}");
            }
            b.Append("],\"buildings\":[");
            FastList<ushort> list = bm.GetOutsideConnections();
            for (int i = 0; i < list.m_size; i++)
            {
                ushort id = list.m_buffer[i];
                BuildingInfo info = bm.m_buildings.m_buffer[id].Info;
                if (i > 0) b.Append(",");
                b.Append("{\"id\":").Append(id)
                 .Append(",\"prefab\":").Append(Q(info != null ? info.name : null))
                 .Append(",\"pos\":").Append(V(bm.m_buildings.m_buffer[id].m_position))
                 .Append(",\"flags\":").Append(Q(bm.m_buildings.m_buffer[id].m_flags.ToString()))
                 .Append("}");
            }
            return b.Append("],\"counts\":").Append(OutsideCounts()).Append("}").ToString();
        }

        public static void Cmd_outside(string[] args, string[] lines, string outPath)
        {
            string mode = args.Length > 0 ? args[0] : "list";
            try
            {
                if (mode == "list") { Answer(outPath, OutsideList()); return; }
                if (mode != "plan" && mode != "connect")
                { Answer(outPath, Fail("outside list | plan [gap] [nospread] [ids] | connect [gap] [nospread] [noforce] [keep] [ids]")); return; }
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); return; }
            bool make = mode == "connect";
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    float gap;
                    List<OutsidePlan> plans = OutsidePlans(args, out gap);
                    if (!make)
                    {
                        StringBuilder b = new StringBuilder("{\"ok\":true,\"gap\":" + F(gap) + ",\"ends\":[");
                        for (int i = 0; i < plans.Count; i++) b.Append(i > 0 ? "," : "").Append(OutsidePlanJson(plans[i]));
                        Answer(outPath, b.Append("]}").ToString());
                        return;
                    }
                    ConnectOutside(plans, gap, !HasOption(args, "noforce"), !HasOption(args, "keep"), outPath);
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        class OutsideMade
        {
            public OutsidePlan Plan;
            public List<ushort> Nodes = new List<ushort>();
            public List<ushort> Segments = new List<ushort>();
            public ushort Outer;
            public string Error;
            public bool Forced, Released;
        }

        // Make the connection building the game refused for an outside node because something
        // overlaps where it goes, the way NetNode.UpdateBuilding would without its overlap test.
        // Simulation thread only.
        static bool ForceOutsideBuilding(ushort nodeId)
        {
            NetManager nm = NetManager.instance;
            BuildingManager bm = BuildingManager.instance;
            if ((nm.m_nodes.m_buffer[nodeId].m_flags & NetNode.Flags.Outside) == 0) return false;
            if (nm.m_nodes.m_buffer[nodeId].m_building != 0) return false;
            NetInfo ni = nm.m_nodes.m_buffer[nodeId].Info;
            if (ni == null || ni.m_netAI == null) return false;
            BuildingInfo b;
            float h;
            ni.m_netAI.GetNodeBuilding(nodeId, ref nm.m_nodes.m_buffer[nodeId], out b, out h);
            if (b == null) return false;
            Vector3 pos = nm.m_nodes.m_buffer[nodeId].m_position;
            pos.y += h;
            float angle = ni.m_netAI.GetNodeBuildingAngle(nodeId, ref nm.m_nodes.m_buffer[nodeId]) * Mathf.PI * 2f;
            ColossalFramework.Math.Randomizer r = new ColossalFramework.Math.Randomizer(nodeId);
            ushort bid;
            if (!bm.CreateBuilding(out bid, ref r, b, pos, angle, 0, nm.m_nodes.m_buffer[nodeId].m_buildIndex + 1)) return false;
            bm.m_buildings.m_buffer[bid].m_flags |= Building.Flags.Untouchable | Building.Flags.FixedHeight;
            nm.m_nodes.m_buffer[nodeId].m_building = bid;
            return true;
        }

        // runs on the simulation thread
        static void ConnectOutside(List<OutsidePlan> plans, float gap, bool force, bool release, string outPath)
        {
            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            List<OutsideMade> made = new List<OutsideMade>();
            foreach (OutsidePlan p in plans)
            {
                OutsideMade m = new OutsideMade();
                m.Plan = p;
                made.Add(m);
                if (p.Why != null) continue;
                NetNode.Flags place = nm.m_nodes.m_buffer[p.Node].m_flags & (NetNode.Flags.OnGround | NetNode.Flags.Underground);
                byte elevation = nm.m_nodes.m_buffer[p.Node].m_elevation;
                int parts = Mathf.Max(1, Mathf.CeilToInt(p.Run / OutsideStep));
                ushort prev = p.Node;
                for (int k = 1; k <= parts; k++)
                {
                    Vector3 pos = Vector3.Lerp(p.From, p.To, (float)k / parts);
                    pos.y = k == parts ? p.To.y : Ground(pos.x, pos.z) + p.Offset;
                    // the segment touching the outside node is the connected piece, as the tool makes it
                    NetInfo piece = k == parts ? p.Last : p.Info;
                    ushort id;
                    if (!nm.CreateNode(out id, ref sm.m_randomizer, piece, pos, sm.m_currentBuildIndex))
                    { m.Error = "node " + k + " of " + parts + " not created"; break; }
                    sm.m_currentBuildIndex++;
                    NetNode.Flags f = nm.m_nodes.m_buffer[id].m_flags & ~(NetNode.Flags.OnGround | NetNode.Flags.Underground);
                    f |= place;
                    if (k == parts) f |= NetNode.Flags.Outside;   // what NetTool.CreateNode does for an outside point
                    nm.m_nodes.m_buffer[id].m_flags = f;
                    nm.m_nodes.m_buffer[id].m_elevation = elevation;
                    m.Nodes.Add(id);
                    // keep the way the old segment runs: if the end was its start, traffic flows
                    // from the new node towards it, so the new segment starts at the new node
                    ushort a = p.NodeIsStart ? id : prev, z = p.NodeIsStart ? prev : id;
                    Vector3 pa = nm.m_nodes.m_buffer[a].m_position, pz = nm.m_nodes.m_buffer[z].m_position;
                    Vector3 dir = new Vector3(pz.x - pa.x, 0, pz.z - pa.z).normalized;
                    ushort seg;
                    if (!nm.CreateSegment(out seg, ref sm.m_randomizer, piece, a, z, dir, -dir,
                                          sm.m_currentBuildIndex, sm.m_currentBuildIndex, p.Invert))
                    { m.Error = "segment " + k + " of " + parts + " not created"; break; }
                    sm.m_currentBuildIndex++;
                    m.Segments.Add(seg);
                    prev = id;
                    if (k == parts) m.Outer = id;
                }
                nm.UpdateNode(p.Node);
                foreach (ushort id in m.Nodes) nm.UpdateNode(id);
                foreach (ushort s in m.Segments) nm.UpdateSegment(s);
            }
            // The building comes when the game next calculates the outer node, and the AI only marks
            // it Incoming or Outgoing when the node is updated with the building in place. So wait,
            // make any building the game refused, update the outer nodes again, wait again, take
            // away any end still without a building, then answer.
            int stage = 0;
            Job job = new Job();
            job.Frames = 30;
            job.Step = delegate
            {
                if (stage == 0)
                {
                    stage = 1;
                    SimulationManager.instance.AddAction(delegate
                    {
                        foreach (OutsideMade m in made)
                        {
                            if (m.Outer == 0) continue;
                            try { if (force) m.Forced = ForceOutsideBuilding(m.Outer); }
                            catch (Exception e) { m.Error = (m.Error != null ? m.Error + "; " : "") + "making the building: " + e.Message; }
                            NetManager.instance.UpdateNode(m.Outer);
                        }
                        stage = 2;
                    });
                    return false;
                }
                if (stage == 1) return false;
                if (stage < 30) { stage++; return false; }
                SimulationManager.instance.AddAction(delegate
                {
                    if (release)
                        foreach (OutsideMade m in made)
                        {
                            if (m.Plan.Why != null || m.Segments.Count == 0) continue;
                            if (m.Outer != 0 && NetManager.instance.m_nodes.m_buffer[m.Outer].m_building != 0) continue;
                            try
                            {
                                foreach (ushort s in m.Segments)
                                    if ((NetManager.instance.m_segments.m_buffer[s].m_flags & NetSegment.Flags.Created) != 0)
                                        NetManager.instance.ReleaseSegment(s, false);
                                m.Released = true;
                            }
                            catch (Exception e) { m.Error = (m.Error != null ? m.Error + "; " : "") + "taking it away: " + e.Message; }
                        }
                    try { Answer(outPath, OutsideMadeJson(made, gap)); }
                    catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
                });
                return true;
            };
            jobs.Add(job);
        }

        static string OutsideMadeJson(List<OutsideMade> made, float gap)
        {
            NetManager nm = NetManager.instance;
            BuildingManager bm = BuildingManager.instance;
            StringBuilder b = new StringBuilder("{\"ok\":true,\"gap\":" + F(gap) + ",\"ends\":[");
            int done = 0;
            for (int i = 0; i < made.Count; i++)
            {
                OutsideMade m = made[i];
                string plan = OutsidePlanJson(m.Plan);
                b.Append(i > 0 ? "," : "").Append(plan.Substring(0, plan.Length - 1));
                if (m.Plan.Why == null)
                {
                    b.Append(",\"newNodes\":[");
                    for (int k = 0; k < m.Nodes.Count; k++) b.Append(k > 0 ? "," : "").Append(m.Nodes[k]);
                    b.Append("],\"newSegments\":[");
                    for (int k = 0; k < m.Segments.Count; k++) b.Append(k > 0 ? "," : "").Append(m.Segments[k]);
                    b.Append("],\"outer\":").Append(m.Outer);
                    if (m.Error != null) b.Append(",\"error\":").Append(Q(m.Error));
                    b.Append(",\"forced\":").Append(m.Forced ? "true" : "false");
                    if (m.Released)
                        b.Append(",\"released\":true,\"warning\":\"no connection building, so the new pieces were taken away again\"");
                    else if (m.Outer != 0)
                    {
                        NetNode n = nm.m_nodes.m_buffer[m.Outer];
                        ushort bid = n.m_building;
                        Building.Flags bf = bid != 0 ? bm.m_buildings.m_buffer[bid].m_flags : Building.Flags.None;
                        b.Append(",\"outerFlags\":").Append(Q(n.m_flags.ToString()))
                         .Append(",\"connectionBuilding\":").Append(bid)
                         .Append(",\"incoming\":").Append((bf & Building.Flags.Incoming) != 0 ? "true" : "false")
                         .Append(",\"outgoing\":").Append((bf & Building.Flags.Outgoing) != 0 ? "true" : "false");
                        if (bid == 0) b.Append(",\"warning\":\"no connection building yet: the game may not have updated the node (is the simulation thread running?)\"");
                        else done++;
                    }
                }
                b.Append("}");
            }
            return b.Append("],\"connected\":").Append(done).Append(",\"counts\":").Append(OutsideCounts()).Append("}").ToString();
        }
    }
}
