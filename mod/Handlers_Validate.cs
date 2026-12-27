// validate: a report of what the game's own road tool would have refused, for every segment
// already in the game (or those in an id range or a box). REPORT ONLY. Nothing here creates,
// moves, refuses or removes a piece, and nothing in the build reads the report to do so: the
// build keeps calling NetManager.CreateSegment directly, the way Move It does, because the
// real streets and rail need shapes the road tool would refuse. See
// review/game_rules/opp_validate.md for the reasoning and the table of which errors are
// expected and which point at a real fault.
//
//   validate [first last] [box x0 z0 x1 z1]
//
// first and last are segment ids (default the whole buffer). With a box, only segments whose
// middle lies inside it are tested. scripts/game.py validate splits the buffer into batches
// so the simulation keeps stepping between them.
//
// How each segment is tested:
//   - NetTool.CreateNode(test: true) in the "upgrade" form: the middle control point's
//     m_segment is the segment itself, so the game tests re-laying that segment where it is,
//     ignores the segment's own corners and its two end nodes in the overlap test, and treats
//     it as one piece. With test true, CreateNode creates and releases nothing.
//   - The segment's prefab gets m_useFixedHeight = true for the call, restored in a finally.
//     Without that, CreateNode swaps the piece for whatever GetInfo would pick, and in the Map
//     Editor that is never a tunnel or slope, so every tunnel would be tested as a surface road.
//   - autoFix is false so the game does not quietly turn the end directions to make them valid.
//   - We call ToolController.BeginColliding ourselves around the call so the collision masks
//     stay ours to read; then EndColliding and ClearColliding so the user's road tool shows no
//     phantom red pieces afterwards.
//   - CannotUpgrade and CannotCrossTrack are masked out (zone-grid and tram rules, meaningless
//     here). They are still listed under "masked" so a first run can confirm that.
// Our own checks, for what the upgrade form skips:
//   - shape: the start and end directions nearly parallel (dot >= 0.8), the game's hairpin test
//   - acute: another segment at either end node within about 41 degrees (dot > 0.75), the
//     game's CanAddSegment test, with the angle, so its hits can be told from corner hits
//   - dup: another segment between the same two nodes
//   - grade: the chord grade against the piece's m_maxSlope
//   - want: the piece the game's GetInfo would choose for these heights over the raw ground,
//     asked of the ground piece's AI, when it differs from the piece built. In the Map Editor
//     GetInfo never picks a tunnel or slope, so tunnel and slope pieces are not asked there
//     (counted under "pieceSkipped").
// The collision hits are split into those sharing an end node with the tested segment (from
// the angle and corner tests) and the rest (from the overlap test, two pieces touching
// without a junction).
//
// Still to be checked in the game (none of this has run yet):
//   - that it compiles to the same result in the game as offline (it was only compiled with
//     build_mod.py --check), and that nothing it touches shows afterwards;
//   - what the game says at junctions known to look right, so the verdict table in
//     opp_validate.md can be calibrated (the upgrade form cuts each neighbour's corner twice);
//   - how long a batch takes ("ms" in each answer);
//   - whether segments built in the last simulation step are missed by the overlap test
//     (NetManager.OverlapQuad skips segments still waiting to update), so run it a moment
//     after a build.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using ColossalFramework;
using ColossalFramework.Math;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const int ValMaxHits = 24;

        static void Cmd_validate(string[] args, string[] lines, string outPath)
        {
            int first = 1, last = int.MaxValue;
            bool useBox = false;
            float bx0 = 0, bz0 = 0, bx1 = 0, bz1 = 0;
            try
            {
                int i = 0;
                if (args.Length >= 2 && args[0] != "box")
                {
                    first = int.Parse(args[0], Inv);
                    last = int.Parse(args[1], Inv);
                    i = 2;
                }
                if (i < args.Length && args[i] == "box")
                {
                    if (args.Length < i + 5) throw new ArgumentException("box needs x0 z0 x1 z1");
                    bx0 = P(args[i + 1]); bz0 = P(args[i + 2]); bx1 = P(args[i + 3]); bz1 = P(args[i + 4]);
                    if (bx0 > bx1) { float t = bx0; bx0 = bx1; bx1 = t; }
                    if (bz0 > bz1) { float t = bz0; bz0 = bz1; bz1 = t; }
                    useBox = true;
                }
                else if (i < args.Length) throw new ArgumentException("validate [first last] [box x0 z0 x1 z1]");
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }

            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Answer(outPath, ValRun(first, last, useBox, bx0, bz0, bx1, bz1));
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // Runs on the simulation thread.
        static string ValRun(int first, int last, bool useBox, float bx0, float bz0, float bx1, float bz1)
        {
            System.Diagnostics.Stopwatch watch = System.Diagnostics.Stopwatch.StartNew();
            NetManager nm = NetManager.instance;
            NetSegment[] segs = nm.m_segments.m_buffer;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            ToolController tc = ToolManager.instance.m_properties;
            bool gameMode = (tc.m_mode & ItemClass.Availability.GameAndAsset) != 0;
            Dictionary<NetInfo, NetInfo> groundOf = ValGroundPieces();
            FastList<NetTool.NodePosition> buf = new FastList<NetTool.NodePosition>();
            const ToolBase.ToolErrors Masked = ToolBase.ToolErrors.CannotUpgrade | ToolBase.ToolErrors.CannotCrossTrack;

            if (first < 1) first = 1;
            if (last > segs.Length - 1) last = segs.Length - 1;
            StringBuilder b = new StringBuilder();
            int tested = 0, reported = 0, pieceSkipped = 0, failed = 0, degenerate = 0, noInfo = 0;
            bool firstItem = true;

            for (int id = first; id <= last; id++)
            {
                if ((segs[id].m_flags & (NetSegment.Flags.Created | NetSegment.Flags.Deleted)) != NetSegment.Flags.Created) continue;
                NetSegment seg = segs[id];
                Vector3 mid = seg.m_middlePosition;
                if (useBox && (mid.x < bx0 || mid.x > bx1 || mid.z < bz0 || mid.z > bz1)) continue;
                NetInfo info = seg.Info;
                if (info == null) { noInfo++; continue; }
                NetNode na = nodes[seg.m_startNode], nb = nodes[seg.m_endNode];
                Vector3 pa = na.m_position, pb = nb.m_position;
                tested++;

                StringBuilder item = new StringBuilder();
                bool report = false;
                string why = null;
                if (VectorUtils.LengthXZ(pb - pa) < 0.01f)
                {
                    degenerate++;
                    report = true;
                    why = "degenerate: its two ends are in the same place";
                }

                // the game's own tests
                ToolBase.ToolErrors err = ToolBase.ToolErrors.None, masked = ToolBase.ToolErrors.None;
                List<int> hitNode = new List<int>(), hitOther = new List<int>(), hitBld = new List<int>();
                if (why == null)
                {
                    NetTool.ControlPoint a = new NetTool.ControlPoint(), m = new NetTool.ControlPoint(), e = new NetTool.ControlPoint();
                    a.m_position = pa; a.m_direction = seg.m_startDirection; a.m_node = seg.m_startNode;
                    a.m_elevation = ValElev(na); a.m_outside = (na.m_flags & NetNode.Flags.Outside) != 0;
                    e.m_position = pb; e.m_direction = -seg.m_endDirection; e.m_node = seg.m_endNode;
                    e.m_elevation = ValElev(nb); e.m_outside = (nb.m_flags & NetNode.Flags.Outside) != 0;
                    m.m_position = mid; m.m_direction = seg.m_startDirection; m.m_segment = (ushort)id;

                    bool fixedBefore = info.m_useFixedHeight;
                    ulong[] hitSegs, hitBlds;
                    tc.BeginColliding(out hitSegs, out hitBlds);
                    try
                    {
                        info.m_useFixedHeight = true;
                        ushort n1, s1; int cost, rate;
                        err = NetTool.CreateNode(info, a, m, e, buf, 1, true, false, false, false, false, false, 0,
                                                 out n1, out s1, out cost, out rate);
                        ValBits(hitSegs, id, hitNode, hitOther, segs, seg.m_startNode, seg.m_endNode);
                        ValBits(hitBlds, 0, hitBld, null, null, 0, 0);
                    }
                    catch (Exception ex)
                    {
                        failed++;
                        report = true;
                        why = "the game's test threw: " + ex.GetType().Name + ": " + ex.Message;
                    }
                    finally
                    {
                        info.m_useFixedHeight = fixedBefore;
                        tc.EndColliding();
                        tc.ClearColliding();
                    }
                    masked = err & Masked;
                    err &= ~Masked;
                    if (err != ToolBase.ToolErrors.None || hitNode.Count > 0 || hitOther.Count > 0 || hitBld.Count > 0) report = true;
                }

                // our own tests
                Vector3 sd = seg.m_startDirection, ed = seg.m_endDirection;
                float shapeDot = sd.x * ed.x + sd.z * ed.z;
                bool shape = shapeDot >= 0.8f;
                if (shape) report = true;

                StringBuilder acute = new StringBuilder();
                ValAcute(acute, seg.m_startNode, id, sd, nodes, segs);
                ValAcute(acute, seg.m_endNode, id, ed, nodes, segs);
                if (acute.Length > 0) report = true;

                StringBuilder dup = new StringBuilder();
                for (int k = 0; k < 8; k++)
                {
                    ushort o = na.GetSegment(k);
                    if (o == 0 || o == id) continue;
                    if ((segs[o].m_startNode == seg.m_startNode && segs[o].m_endNode == seg.m_endNode)
                        || (segs[o].m_startNode == seg.m_endNode && segs[o].m_endNode == seg.m_startNode))
                        dup.Append(dup.Length > 0 ? "," : "").Append(o);
                }
                if (dup.Length > 0) report = true;

                float chord = VectorUtils.LengthXZ(pb - pa);
                float grade = chord > 0.01f ? Mathf.Abs(pb.y - pa.y) / chord : 0f;
                bool steep = grade > info.m_maxSlope + 0.0001f;
                if (steep) report = true;

                // the piece the game would choose here
                string want = null, wantErrors = null;
                float minE = 0, maxE = 0;
                NetInfo ground;
                if (why == null && groundOf.TryGetValue(info, out ground) && ground.m_netAI != null)
                {
                    bool under = info.m_netAI.IsUnderground() || ValIsSlope(ground, info);
                    if (under && !gameMode) pieceSkipped++;
                    else
                    {
                        try
                        {
                            bool curved;
                            float length;
                            ValElevations(info, seg, na, nb, mid, out minE, out maxE, out curved, out length);
                            ToolBase.ToolErrors werr = ToolBase.ToolErrors.None;
                            NetInfo w = ground.m_netAI.GetInfo(minE, maxE, length, false, false, curved, false, ref werr);
                            if (w != null && w != info) { want = w.name; report = true; }
                            if (werr != ToolBase.ToolErrors.None) { wantErrors = werr.ToString(); report = true; }
                        }
                        catch (Exception ex)
                        {
                            failed++;
                            report = true;
                            why = "asking which piece the game would choose threw: " + ex.GetType().Name + ": " + ex.Message;
                        }
                    }
                }

                if (!report) continue;
                reported++;
                item.Append("{\"seg\":").Append(id)
                    .Append(",\"prefab\":").Append(Q(info.name))
                    .Append(",\"a\":").Append(seg.m_startNode).Append(",\"b\":").Append(seg.m_endNode)
                    .Append(",\"pos\":").Append(V(mid))
                    .Append(",\"ends\":[").Append(V(pa)).Append(",").Append(V(pb)).Append("]")
                    .Append(",\"length\":").Append(F(chord))
                    .Append(",\"errors\":").Append(Q(err == ToolBase.ToolErrors.None ? "" : err.ToString()));
                if (masked != ToolBase.ToolErrors.None) item.Append(",\"masked\":").Append(Q(masked.ToString()));
                if (why != null) item.Append(",\"problem\":").Append(Q(why));
                if (hitNode.Count > 0) item.Append(",\"hitAtNode\":").Append(ValIds(hitNode, segs));
                if (hitOther.Count > 0) item.Append(",\"hitOverlap\":").Append(ValIds(hitOther, segs));
                if (hitBld.Count > 0) item.Append(",\"hitBuildings\":").Append(ValBuildings(hitBld));
                if (shape) item.Append(",\"shape\":").Append(F(shapeDot));
                if (acute.Length > 0) item.Append(",\"acute\":[").Append(acute).Append("]");
                if (dup.Length > 0) item.Append(",\"dup\":[").Append(dup).Append("]");
                if (steep) item.Append(",\"grade\":").Append(F(grade)).Append(",\"maxSlope\":").Append(F(info.m_maxSlope));
                if (want != null) item.Append(",\"want\":").Append(Q(want));
                if (wantErrors != null) item.Append(",\"wantErrors\":").Append(Q(wantErrors));
                if (want != null || wantErrors != null)
                    item.Append(",\"elevation\":[").Append(F(minE)).Append(",").Append(F(maxE)).Append("]");
                if ((err & ToolBase.ToolErrors.CannotBuildOnWater) != 0)
                {
                    TerrainManager tm = TerrainManager.instance;
                    item.Append(",\"water\":[").Append(F(tm.WaterLevel(VectorUtils.XZ(pa)))).Append(",")
                        .Append(F(tm.WaterLevel(VectorUtils.XZ(pb)))).Append("]");
                }
                item.Append("}");
                if (!firstItem) b.Append(",");
                firstItem = false;
                b.Append(item.ToString());
            }

            watch.Stop();
            return "{\"ok\":true,\"mode\":" + Q(tc.m_mode.ToString())
                + ",\"first\":" + first + ",\"last\":" + last + ",\"size\":" + segs.Length
                + ",\"tested\":" + tested + ",\"reported\":" + reported
                + ",\"pieceSkipped\":" + pieceSkipped + ",\"failed\":" + failed
                + ",\"degenerate\":" + degenerate + ",\"noInfo\":" + noInfo
                + ",\"ms\":" + watch.ElapsedMilliseconds
                + ",\"items\":[" + b.ToString() + "]}";
        }

        // The node's height over the ground as a control point carries it: negative underground.
        static float ValElev(NetNode n)
        {
            return (n.m_flags & NetNode.Flags.Underground) != 0 ? -(float)n.m_elevation : (float)n.m_elevation;
        }

        // Every elevated, bridge, slope and tunnel piece, and every ground piece itself, mapped to
        // its ground piece, whose AI's GetInfo chooses among them.
        static Dictionary<NetInfo, NetInfo> ValGroundPieces()
        {
            Dictionary<NetInfo, NetInfo> map = new Dictionary<NetInfo, NetInfo>();
            uint n = (uint)PrefabCollection<NetInfo>.LoadedCount();
            for (uint i = 0; i < n; i++)
            {
                NetInfo g = PrefabCollection<NetInfo>.GetLoaded(i);
                if (g == null || g.m_netAI == null) continue;
                RoadAI r = g.m_netAI as RoadAI;
                TrainTrackAI t = g.m_netAI as TrainTrackAI;
                if (r != null)
                {
                    ValMap(map, g, g); ValMap(map, r.m_elevatedInfo, g); ValMap(map, r.m_bridgeInfo, g);
                    ValMap(map, r.m_slopeInfo, g); ValMap(map, r.m_tunnelInfo, g);
                }
                else if (t != null)
                {
                    ValMap(map, g, g); ValMap(map, t.m_elevatedInfo, g); ValMap(map, t.m_bridgeInfo, g);
                    ValMap(map, t.m_slopeInfo, g); ValMap(map, t.m_tunnelInfo, g);
                }
            }
            return map;
        }

        static void ValMap(Dictionary<NetInfo, NetInfo> map, NetInfo piece, NetInfo ground)
        {
            if (piece != null && !map.ContainsKey(piece)) map[piece] = ground;
        }

        static bool ValIsSlope(NetInfo ground, NetInfo info)
        {
            RoadAI r = ground.m_netAI as RoadAI;
            if (r != null) return r.m_slopeInfo == info || r.m_tunnelInfo == info;
            TrainTrackAI t = ground.m_netAI as TrainTrackAI;
            if (t != null) return t.m_slopeInfo == info || t.m_tunnelInfo == info;
            return false;
        }

        // The ground the game samples, as NetTool.CreateNode does: raw heights, or the block
        // heights where they are much lower, for pieces that don't block water.
        static float ValTerrain(NetInfo info, Vector3 p)
        {
            TerrainManager tm = TerrainManager.instance;
            float h = tm.SampleRawHeightSmooth(p);
            if (!info.m_blockWater)
            {
                float bh = tm.SampleBlockHeightSmooth(p);
                if (bh < h - 15f) h = bh;
            }
            return h;
        }

        // The heights over the ground that CreateNode hands to GetInfo for a one-piece build
        // (NetTool.cs, the loop over nodeBuffer that picks netInfo2).
        static void ValElevations(NetInfo info, NetSegment seg, NetNode na, NetNode nb, Vector3 mid,
                                  out float minE, out float maxE, out bool curved, out float length)
        {
            Vector3 pa = na.m_position, pb = nb.m_position;
            float e0 = pa.y - ValTerrain(info, pa);
            float e1 = pb.y - ValTerrain(info, pb);
            if ((na.m_flags & NetNode.Flags.Underground) == 0 && e0 < 0f) e0 = 0f;
            if ((nb.m_flags & NetNode.Flags.Underground) == 0 && e1 < 0f) e1 = 0f;
            minE = Mathf.Min(e0, e1);
            maxE = Mathf.Max(e0, e1);
            bool smoothA = (na.m_flags & NetNode.Flags.Middle) != 0;
            bool smoothB = (nb.m_flags & NetNode.Flags.Middle) != 0;
            Vector3 m1, m2;
            NetSegment.CalculateMiddlePoints(pa, seg.m_startDirection, pb, seg.m_endDirection, smoothA, smoothB, out m1, out m2);
            if (maxE >= -8f)
            {
                for (int k = 1; k < 8; k++)
                {
                    Vector3 p = Bezier3.Position(pa, m1, m2, pb, k / 8f);
                    maxE = Mathf.Max(maxE, p.y - ValTerrain(info, p));
                }
            }
            if (e0 > -0.1f && e0 < 0.1f && e1 > -0.1f && e1 < 0.1f && maxE < 11f) maxE = 0f;
            else if (e0 < 0.1f && e1 < 0.1f && maxE > 0f && maxE < 11f) maxE = 0f;
            Vector3 sd = seg.m_startDirection, ed = -seg.m_endDirection;
            curved = sd.x * ed.x + sd.z * ed.z <= 0.999f;
            length = new Vector2(pa.x - mid.x, pa.z - mid.z).magnitude + new Vector2(mid.x - pb.x, mid.z - pb.z).magnitude;
            if (float.IsNaN(length)) length = 0f;
        }

        // Every other segment at the node whose outward direction is within dot 0.75 of ours,
        // as {"node":n,"seg":s,"angle":degrees}, which is what NetTool.CanAddSegment refuses.
        static void ValAcute(StringBuilder b, ushort node, int self, Vector3 dir, NetNode[] nodes, NetSegment[] segs)
        {
            Vector2 d = new Vector2(dir.x, dir.z).normalized;
            for (int k = 0; k < 8; k++)
            {
                ushort o = nodes[node].GetSegment(k);
                if (o == 0 || o == self) continue;
                Vector3 od = segs[o].m_startNode == node ? segs[o].m_startDirection : segs[o].m_endDirection;
                float dot = dir.x * od.x + dir.z * od.z;
                if (dot <= 0.75f) continue;
                float ang = Vector2.Angle(d, new Vector2(od.x, od.z));
                if (b.Length > 0) b.Append(",");
                b.Append("{\"node\":").Append(node).Append(",\"seg\":").Append(o).Append(",\"angle\":").Append(F(ang)).Append("}");
            }
        }

        // Ids set in a collision mask (bit id & 63 of word id >> 6), less self. With segs given,
        // they are split into those sharing node a or b with the tested segment and the rest.
        static void ValBits(ulong[] mask, int self, List<int> atNode, List<int> other, NetSegment[] segs, ushort a, ushort b)
        {
            if (mask == null) return;
            for (int w = 0; w < mask.Length; w++)
            {
                ulong bits = mask[w];
                if (bits == 0) continue;
                for (int k = 0; k < 64; k++)
                {
                    if ((bits & (1UL << k)) == 0) continue;
                    int id = (w << 6) | k;
                    if (id == self || id == 0) continue;
                    if (segs == null) { atNode.Add(id); continue; }
                    bool shares = segs[id].m_startNode == a || segs[id].m_endNode == a || segs[id].m_startNode == b || segs[id].m_endNode == b;
                    (shares ? atNode : other).Add(id);
                }
            }
        }

        static string ValIds(List<int> ids, NetSegment[] segs)
        {
            StringBuilder b = new StringBuilder("[");
            for (int i = 0; i < ids.Count && i < ValMaxHits; i++)
            {
                NetInfo info = segs[ids[i]].Info;
                if (i > 0) b.Append(",");
                b.Append("{\"seg\":").Append(ids[i]).Append(",\"prefab\":").Append(Q(info != null ? info.name : null)).Append("}");
            }
            return b.Append("]").ToString();
        }

        static string ValBuildings(List<int> ids)
        {
            Building[] blds = BuildingManager.instance.m_buildings.m_buffer;
            StringBuilder b = new StringBuilder("[");
            for (int i = 0; i < ids.Count && i < ValMaxHits; i++)
            {
                BuildingInfo info = ids[i] < blds.Length ? blds[ids[i]].Info : null;
                if (i > 0) b.Append(",");
                b.Append("{\"building\":").Append(ids[i]).Append(",\"prefab\":").Append(Q(info != null ? info.name : null)).Append("}");
            }
            return b.Append("]").ToString();
        }
    }
}
