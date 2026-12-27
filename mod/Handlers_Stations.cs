// Commands for railway stations: list the train station buildings the game has, place one on
// the railway so its own track joins the line, and take one away again. See Handlers.cs for
// how commands arrive. scripts/game.py sends them (stationinfo, station, stationremove), and
// scripts/make_stations.py works out where each Wellington station goes.
//
//   stationinfo [text]
//       Every building whose AI is a transport station or depot for trains, or that carries
//       train track of its own, with its size in cells, its AI, and its train track: every
//       track node in the building's own frame, the open ends (where a line joins) and the
//       length of the track from end to end. The text, if given, filters on the name.
//
//   station x z dx dz [side=left|right|any] [anchor=centre|end] [margin=M] [width=W] [y=Y]
//           [joins=all|one|throat] [dry]
//   <prefab name on the second line>
//   [for joins=throat, the throat's lines: see LayThroat]
//       Places the station so its track runs through x z in the direction dx dz, and joins it
//       to the railway there. side says which side of that direction the building goes;
//       anchor=centre puts the middle of the station's track at x z, and anchor=end puts its
//       far end (the buffers of a terminus) at x z. y sets the building's height, and so its
//       track's, instead of the game's choice (for a roadside building the ground 8 m past
//       its front); scripts/make_stations.py picks it so the joins climb gently. joins=one
//       joins only one open end to each loose end of the line, the nearest, and leaves the
//       others unjoined: a terminus's six tracks would otherwise all be curved into the one
//       loose end of a single line and lie on top of each other there. The tracks left over
//       need a throat laid by hand. joins=throat lays one instead of the joins: a ladder of
//       turnouts from every open end to the loose end of the line, given as nodes and pieces on
//       the lines after the prefab (scripts/throat.py works it out and checks it offline; the
//       margin must take out the line as far as the throat reaches). dry works it all out and
//       changes nothing; with joins=throat it also matches the throat's ends to the station's
//       open ends and the loose end the cut would leave.
//
//   stationremove id
//       Releases a building made by station (and its sub-buildings and own track). The line
//       taken out to make room for it is not put back; rebuild the network for that.
//
// How a station's track joins the line, read from the game's code:
//   - BuildingManager.CreateBuilding calls the building AI's CreateBuilding, which ends in
//     BuildingAI.CreateBuilding and BuildingDecoration.LoadPaths. LoadPaths builds each of the
//     asset's paths (BuildingInfo.m_paths) with NetTool.CreateNode, so the station's own track
//     pieces appear with the building. Their nodes are marked Untouchable and linked to the
//     building through Building.m_netNode and NetNode.m_nextBuildingNode.
//   - Before building a path end, LoadPaths casts a ray 8 m above it, 16 m long, at networks
//     of the same kind, and snaps to a node or segment it hits within the path's
//     m_maxSnapDistance (usually a fraction of a metre). That is how a station placed by hand
//     joins track that ends exactly at its ends. Our line seldom ends just there, and a line
//     running straight through the station would be left lying under its platforms.
//   - So this command does the joining itself: it takes out the line's segments that run
//     along the station (within its width, roughly parallel, from one end to the other plus a
//     margin), creates the building, and then lays new pieces from each open end of the
//     station's track to the nearest loose end of the line on the same side, curving to meet
//     both ends smoothly. Pieces longer than 80 m are split.
//   - The building tool also creates sub-buildings (BuildingInfo.m_subBuildings) at their
//     offset and angle, chained by m_subBuilding and m_parentBuilding and marked
//     Untouchable. This command does the same, since BuildingManager.CreateBuilding does not.
//   - Building.CalculatePosition puts a building's offset (x, z) at
//     position + x (cos a, sin a) + z (sin a, -cos a) in world x and z, for angle a.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const float StationJoinPiece = 80f;     // longest piece laid to join a station to the line

        // A train track node of a station asset, in the frame of the building placed at the
        // origin with angle 0 (so x east, z north).
        class StationNode { public Vector3 P; public bool End; public bool Open; }

        static bool IsTrainNet(NetInfo info)
        {
            return info != null && info.m_class != null
                && info.m_class.m_service == ItemClass.Service.PublicTransport
                && info.m_class.m_subService == ItemClass.SubService.PublicTransportTrain;
        }

        // world offset of a building-frame offset for a building at angle a (Building.CalculatePosition)
        static Vector3 BuildingOffset(float a, Vector3 off)
        {
            float c = Mathf.Cos(a), s = Mathf.Sin(a);
            return new Vector3(off.x * c + off.z * s, off.y, off.x * s - off.z * c);
        }

        // rotate x z by angle a, the turn a building at angle a applies to its frame
        static Vector3 Turn(float a, Vector3 v)
        {
            float c = Mathf.Cos(a), s = Mathf.Sin(a);
            return new Vector3(v.x * c - v.z * s, v.y, v.x * s + v.z * c);
        }

        // The train track nodes of a station and its sub-buildings, for the building at the
        // origin with angle 0. A node is an end when only one track path touches it, and open
        // when it is an end on or beyond the edge of the lot (a buffer stop sits inside it).
        static List<StationNode> StationTrack(BuildingInfo info)
        {
            List<Vector3> pts = new List<Vector3>();
            List<int> uses = new List<int>();
            List<Vector2> lots = new List<Vector2>();   // half sizes of each lot ...
            List<Vector3> lotAt = new List<Vector3>();  // ... its centre ...
            List<float> lotAngle = new List<float>();   // ... and angle
            AddStationPaths(info, Vector3.zero, 0f, pts, uses, lots, lotAt, lotAngle);
            if (info.m_subBuildings != null)
                foreach (BuildingInfo.SubInfo sub in info.m_subBuildings)
                    if (sub != null && sub.m_buildingInfo != null)
                        AddStationPaths(sub.m_buildingInfo, sub.m_position, sub.m_angle * Mathf.Deg2Rad,
                                        pts, uses, lots, lotAt, lotAngle);
            List<StationNode> nodes = new List<StationNode>();
            for (int i = 0; i < pts.Count; i++)
            {
                StationNode n = new StationNode();
                n.P = pts[i];
                n.End = uses[i] == 1;
                if (n.End)
                {
                    // inside every lot by more than 2 m means a buffer stop, not an open end
                    bool inside = false;
                    for (int k = 0; k < lots.Count && !inside; k++)
                    {
                        Vector3 rel = Turn(-lotAngle[k], pts[i] - lotAt[k]);
                        inside = Mathf.Abs(rel.x) < lots[k].x - 2f && Mathf.Abs(rel.z) < lots[k].y - 2f;
                    }
                    n.Open = !inside;
                }
                nodes.Add(n);
            }
            // if nothing looks open, every end counts
            bool anyOpen = false;
            foreach (StationNode n in nodes) anyOpen |= n.Open;
            if (!anyOpen) foreach (StationNode n in nodes) n.Open = n.End;
            return nodes;
        }

        static void AddStationPaths(BuildingInfo info, Vector3 at, float angle, List<Vector3> pts, List<int> uses,
                                    List<Vector2> lots, List<Vector3> lotAt, List<float> lotAngle)
        {
            lots.Add(new Vector2(info.m_cellWidth * 4f, info.m_cellLength * 4f));
            lotAt.Add(at);
            lotAngle.Add(angle);
            if (info.m_paths == null) return;
            foreach (BuildingInfo.PathInfo path in info.m_paths)
            {
                if (path == null || path.m_nodes == null || path.m_nodes.Length < 2 || !IsTrainNet(path.m_finalNetInfo)) continue;
                for (int j = 0; j < path.m_nodes.Length; j++)
                {
                    Vector3 p = at + BuildingOffset(angle, path.m_nodes[j]);
                    int found = -1;
                    for (int k = 0; k < pts.Count && found < 0; k++)
                        if ((pts[k] - p).sqrMagnitude < 0.25f) found = k;
                    // a path's inner nodes join two of its own segments; its two ends one each
                    int add = (j == 0 || j == path.m_nodes.Length - 1) ? 1 : 2;
                    if (found < 0) { pts.Add(p); uses.Add(add); }
                    else uses[found] += add;
                }
            }
        }

        static bool IsTrainStation(BuildingInfo info)
        {
            DepotAI depot = info.m_buildingAI as DepotAI;
            if (depot != null)
            {
                if (depot.m_transportInfo != null && depot.m_transportInfo.m_transportType == TransportInfo.TransportType.Train) return true;
                if (depot.m_secondaryTransportInfo != null && depot.m_secondaryTransportInfo.m_transportType == TransportInfo.TransportType.Train) return true;
            }
            if (info.m_paths != null)
                foreach (BuildingInfo.PathInfo p in info.m_paths)
                    if (p != null && IsTrainNet(p.m_finalNetInfo)) return true;
            return false;
        }

        // stationinfo [text]
        public static void Cmd_stationinfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                string filter = string.Join(" ", args);
                StringBuilder b = new StringBuilder("{\"ok\":true,\"stations\":[");
                bool first = true;
                int n = PrefabCollection<BuildingInfo>.LoadedCount();
                for (uint i = 0; i < n; i++)
                {
                    BuildingInfo info = PrefabCollection<BuildingInfo>.GetLoaded(i);
                    if (info == null || !IsTrainStation(info)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    if (!first) b.Append(",");
                    first = false;
                    b.Append(StationJson(info));
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        static string StationJson(BuildingInfo info)
        {
            DepotAI depot = info.m_buildingAI as DepotAI;
            StringBuilder b = new StringBuilder("{\"name\":" + Q(info.name)
                + ",\"ai\":" + Q(info.m_buildingAI != null ? info.m_buildingAI.GetType().Name : null)
                + ",\"width\":" + info.m_cellWidth + ",\"length\":" + info.m_cellLength
                + ",\"service\":" + Q(info.m_class != null ? info.m_class.m_service + "/" + info.m_class.m_subService : null)
                + ",\"transport\":" + Q(depot != null && depot.m_transportInfo != null ? depot.m_transportInfo.m_transportType.ToString() : null)
                + ",\"secondTransport\":" + Q(depot != null && depot.m_secondaryTransportInfo != null ? depot.m_secondaryTransportInfo.m_transportType.ToString() : null)
                + ",\"fixedHeight\":" + (info.m_fixedHeight ? "true" : "false")
                + ",\"subBuildings\":[");
            if (info.m_subBuildings != null)
                for (int k = 0; k < info.m_subBuildings.Length; k++)
                {
                    BuildingInfo.SubInfo s = info.m_subBuildings[k];
                    b.Append(k > 0 ? "," : "").Append(Q(s != null && s.m_buildingInfo != null ? s.m_buildingInfo.name : null));
                }
            b.Append("],\"trackNets\":[");
            Dictionary<string, bool> nets = new Dictionary<string, bool>();
            float snap = 0f;
            if (info.m_paths != null)
                foreach (BuildingInfo.PathInfo p in info.m_paths)
                    if (p != null && IsTrainNet(p.m_finalNetInfo))
                    {
                        nets[p.m_finalNetInfo.name] = true;
                        snap = Mathf.Max(snap, p.m_maxSnapDistance);
                    }
            bool f = true;
            foreach (string k in nets.Keys) { b.Append(f ? "" : ",").Append(Q(k)); f = false; }
            List<StationNode> track = StationTrack(info);
            b.Append("],\"maxSnap\":").Append(F(snap)).Append(",\"track\":[");
            for (int k = 0; k < track.Count; k++)
                b.Append(k > 0 ? "," : "").Append(V(track[k].P));
            b.Append("],\"openEnds\":[");
            f = true;
            foreach (StationNode t in track) if (t.Open) { b.Append(f ? "" : ",").Append(V(t.P)); f = false; }
            b.Append("],\"bufferEnds\":[");
            f = true;
            foreach (StationNode t in track) if (t.End && !t.Open) { b.Append(f ? "" : ",").Append(V(t.P)); f = false; }
            Vector3 u, c; float half;
            StationAxis(info, track, out u, out c, out half);
            b.Append("],\"axis\":").Append(V(u)).Append(",\"centre\":").Append(V(c)).Append(",\"trackLength\":").Append(F(2 * half)).Append("}");
            return b.ToString();
        }

        // The station track's axis: the direction the track paths run (each path's first node to
        // its last, longer than 40 m, turned to agree and weighted by length), the middle of the
        // track along it at the mean of the nodes across it, and half the track's length along it.
        // The two nodes furthest apart, used before, run corner to corner across a station with
        // several parallel tracks: 28 degrees off for "End of the line Trainstation".
        static void StationAxis(BuildingInfo info, List<StationNode> track, out Vector3 u, out Vector3 c, out float half)
        {
            List<Vector3> chords = new List<Vector3>();
            AddPathChords(info, Vector3.zero, 0f, chords);
            if (info.m_subBuildings != null)
                foreach (BuildingInfo.SubInfo sub in info.m_subBuildings)
                    if (sub != null && sub.m_buildingInfo != null)
                        AddPathChords(sub.m_buildingInfo, sub.m_position, sub.m_angle * Mathf.Deg2Rad, chords);
            Vector3 sum = Vector3.zero, first = Vector3.zero;
            foreach (Vector3 v in chords)
            {
                if (v.magnitude < 40f) continue;
                if (first == Vector3.zero) first = v;
                sum += Vector3.Dot(v, first) >= 0 ? v : -v;
            }
            if (sum.sqrMagnitude < 1e-6f)
            {
                // no long path: fall back on the two nodes furthest apart
                float best = -1f;
                for (int i = 0; i < track.Count; i++)
                    for (int j = i + 1; j < track.Count; j++)
                    {
                        Vector3 d = track[j].P - track[i].P; d.y = 0;
                        if (d.sqrMagnitude > best) { best = d.sqrMagnitude; sum = d; }
                    }
            }
            u = sum.sqrMagnitude > 1e-6f ? sum.normalized : Vector3.right;
            Vector3 across = new Vector3(-u.z, 0, u.x);
            float aMin = float.MaxValue, aMax = float.MinValue, lat = 0f;
            foreach (StationNode t in track)
            {
                float a = Vector3.Dot(t.P, u);
                aMin = Mathf.Min(aMin, a); aMax = Mathf.Max(aMax, a);
                lat += Vector3.Dot(t.P, across);
            }
            if (track.Count == 0) { aMin = aMax = 0f; }
            else lat /= track.Count;
            c = u * ((aMin + aMax) * 0.5f) + across * lat;
            c.y = 0;
            half = (aMax - aMin) * 0.5f;
        }

        // each train path's first node to its last, flat, in the frame StationTrack uses
        static void AddPathChords(BuildingInfo info, Vector3 at, float angle, List<Vector3> chords)
        {
            if (info.m_paths == null) return;
            foreach (BuildingInfo.PathInfo path in info.m_paths)
            {
                if (path == null || path.m_nodes == null || path.m_nodes.Length < 2 || !IsTrainNet(path.m_finalNetInfo)) continue;
                Vector3 v = BuildingOffset(angle, path.m_nodes[path.m_nodes.Length - 1]) - BuildingOffset(angle, path.m_nodes[0]);
                v.y = 0;
                chords.Add(v);
            }
        }

        static Vector3 SegDirAt(ref NetSegment s, ushort node)
        {
            return s.m_startNode == node ? s.m_startDirection : s.m_endDirection;
        }

        // station x z dx dz [side=..] [anchor=..] [margin=..] [width=..] [y=..] [joins=..] [dry], prefab on line 2
        public static void Cmd_station(string[] args, string[] lines, string outPath)
        {
            float x, z, dx, dz, margin = 30f, width = -1f, yAt = float.NaN;
            string side = "any", anchor = "centre", joinMode = "all";
            bool dry = false;
            string prefab = lines.Length > 1 ? lines[1].Trim() : "";
            try
            {
                if (args.Length < 4 || prefab.Length == 0) throw new ArgumentException(
                    "station x z dx dz [side=left|right|any] [anchor=centre|end] [margin=M] [width=W] [y=Y] [joins=all|one] [dry], prefab name on the next line");
                x = P(args[0]); z = P(args[1]); dx = P(args[2]); dz = P(args[3]);
                for (int i = 4; i < args.Length; i++)
                {
                    string a = args[i];
                    if (a == "dry") dry = true;
                    else if (a.StartsWith("side=")) side = a.Substring(5);
                    else if (a.StartsWith("anchor=")) anchor = a.Substring(7);
                    else if (a.StartsWith("margin=")) margin = P(a.Substring(7));
                    else if (a.StartsWith("y=")) yAt = P(a.Substring(2));
                    else if (a.StartsWith("width=")) width = P(a.Substring(6));
                    else if (a.StartsWith("joins="))
                    {
                        joinMode = a.Substring(6);
                        if (joinMode != "all" && joinMode != "one" && joinMode != "throat")
                            throw new ArgumentException("joins= takes all, one or throat");
                    }
                    else throw new ArgumentException("unknown option " + a);
                }
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            if (joinMode == "throat" && lines.Length < 3) { Answer(outPath, Fail("joins=throat needs the throat's lines after the prefab")); return; }
            string[] throatLines = new string[Math.Max(0, lines.Length - 2)];
            if (throatLines.Length > 0) Array.Copy(lines, 2, throatLines, 0, throatLines.Length);
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, PlaceStation(prefab, x, z, dx, dz, side, anchor, margin, width, yAt, joinMode, dry, throatLines)); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string PlaceStation(string prefab, float x, float z, float dx, float dz, string side, string anchor,
                                   float margin, float width, float yAt, string joinMode, bool dry, string[] throatLines)
        {
            BuildingInfo info = PrefabCollection<BuildingInfo>.FindLoaded(prefab);
            if (info == null) return Fail("no building prefab " + prefab);
            List<StationNode> track = StationTrack(info);
            if (track.Count < 2) return Fail(prefab + " has no train track of its own");
            List<string> notes = new List<string>();

            Vector3 d = new Vector3(dx, 0, dz).normalized;
            Vector3 left = new Vector3(-d.z, 0, d.x);
            Vector3 T = new Vector3(x, 0, z);
            Vector3 u0, c0; float half;
            StationAxis(info, track, out u0, out c0, out half);

            // which way along the axis the open ends lie, for a terminus
            float openMin = float.MaxValue, openMax = float.MinValue;
            foreach (StationNode t in track)
                if (t.Open) { float p = Vector3.Dot(t.P - c0, u0); openMin = Mathf.Min(openMin, p); openMax = Mathf.Max(openMax, p); }
            bool terminus = openMax < 0.25f * half || openMin > -0.25f * half;

            // two ways to lay the axis along d; pick by the side asked for, or for a terminus
            // so the open ends face back down the line (against d)
            float baseAngle = Mathf.Atan2(d.z, d.x) - Mathf.Atan2(u0.z, u0.x);
            float angle = baseAngle; Vector3 pos = Vector3.zero; string why = "";
            float[] tries = { baseAngle, baseAngle + Mathf.PI };
            float bestScore = float.MinValue;
            foreach (float a in tries)
            {
                Vector3 ref0 = anchor == "end" ? c0 + u0 * half : c0;
                // for the end anchor, the end that lands furthest along d goes at x z
                if (anchor == "end" && Vector3.Dot(Turn(a, u0), d) < 0) ref0 = c0 - u0 * half;
                Vector3 p = T - Turn(a, ref0); p.y = 0;
                float lat = Vector3.Dot(p - T, left);
                float score;
                if (terminus)
                {
                    float openAlong = Vector3.Dot(Turn(a, u0), d) * (openMax > 0.25f * half ? 1f : -1f);
                    score = -openAlong;
                }
                else if (side == "left") score = lat;
                else if (side == "right") score = -lat;
                else score = a == baseAngle ? 1 : 0;
                if (score > bestScore) { bestScore = score; angle = a; pos = p; why = terminus ? "terminus: open ends face back down the line" : "side " + side; }
            }
            if (terminus && side != "any") notes.Add("a terminus faces its open ends down the line, so side=" + side + " was not used");
            while (angle < 0) angle += 2 * Mathf.PI;
            while (angle >= 2 * Mathf.PI) angle -= 2 * Mathf.PI;
            float minY, maxY, buildingY;
            Building.SampleBuildingHeight(pos, angle, info.m_cellWidth, info.m_cellLength, info, out minY, out maxY, out buildingY);
            pos.y = buildingY;
            if (!float.IsNaN(yAt))
            {
                notes.Add("height " + F(yAt) + " given; the game would have used " + F(buildingY));
                pos.y = yAt;
            }

            // the station's track in the world, and the stretch of line it replaces
            List<Vector3> ends = new List<Vector3>();
            float along0 = float.MaxValue, along1 = float.MinValue, latMax = 0f;
            foreach (StationNode t in track)
            {
                Vector3 w = pos + Turn(angle, t.P); w.y = pos.y + t.P.y;
                float al = Vector3.Dot(w - T, d), lt = Mathf.Abs(Vector3.Dot(w - T, left));
                along0 = Mathf.Min(along0, al); along1 = Mathf.Max(along1, al); latMax = Mathf.Max(latMax, lt);
                if (t.Open) ends.Add(w);
            }
            float corridor = width > 0 ? width : latMax + 6f;
            float cut0 = along0 - margin, cut1 = along1 + margin;

            NetManager nm = NetManager.instance;
            NetSegment[] sb = nm.m_segments.m_buffer;
            NetNode[] nb = nm.m_nodes.m_buffer;
            List<ushort> cut = new List<ushort>();
            Dictionary<ushort, bool> touched = new Dictionary<ushort, bool>();
            for (int i = 1; i < sb.Length; i++)
            {
                if ((sb[i].m_flags & NetSegment.Flags.Created) == 0 || (sb[i].m_flags & NetSegment.Flags.Untouchable) != 0) continue;
                if (!IsTrainNet(sb[i].Info)) continue;
                Vector3 pa = nb[sb[i].m_startNode].m_position, pd = nb[sb[i].m_endNode].m_position, pb, pc;
                NetSegment.CalculateMiddlePoints(pa, sb[i].m_startDirection, pd, sb[i].m_endDirection, true, true, out pb, out pc);
                Vector3 chord = pd - pa; chord.y = 0;
                if (chord.sqrMagnitude < 0.01f) continue;
                // roughly parallel to the station: a line crossing it stays
                if (Mathf.Abs(Vector3.Dot(chord.normalized, d)) < Mathf.Cos(35f * Mathf.Deg2Rad)) continue;
                bool inside = false;
                for (int k = 0; k <= 10 && !inside; k++)
                {
                    Vector3 q = Bezier3Point(pa, pb, pc, pd, k / 10f) - T;
                    float al = Vector3.Dot(q, d), lt = Mathf.Abs(Vector3.Dot(q, left));
                    inside = al >= cut0 && al <= cut1 && lt <= corridor;
                }
                if (!inside) continue;
                cut.Add((ushort)i);
                touched[sb[i].m_startNode] = true;
                touched[sb[i].m_endNode] = true;
            }

            StringBuilder b = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false")
                + ",\"prefab\":" + Q(info.name) + ",\"position\":" + V(pos)
                + ",\"angle\":" + F(angle) + ",\"angleDegrees\":" + F(angle * Mathf.Rad2Deg)
                + ",\"placement\":" + Q(why) + ",\"joinMode\":" + Q(joinMode) + ",\"terminus\":" + (terminus ? "true" : "false")
                + ",\"trackFrom\":" + F(along0) + ",\"trackTo\":" + F(along1) + ",\"corridor\":" + F(corridor)
                + ",\"ground\":[" + F(minY) + "," + F(maxY) + "]");
            b.Append(",\"openEnds\":[");
            for (int k = 0; k < ends.Count; k++) b.Append(k > 0 ? "," : "").Append(V(ends[k]));
            b.Append("],\"cutSegments\":[");
            for (int k = 0; k < cut.Count; k++) b.Append(k > 0 ? "," : "").Append(cut[k]);
            b.Append("]");

            if (dry)
            {
                if (cut.Count == 0) notes.Add("no railway runs along the station here");
                if (joinMode == "throat")
                {
                    // the loose ends the cut would leave: touched nodes with a piece not in the cut
                    List<ushort> endIds = new List<ushort>(), looseIds = new List<ushort>();
                    List<Vector3> loosePos = new List<Vector3>();
                    foreach (Vector3 e in ends) endIds.Add(0);
                    foreach (ushort n in touched.Keys)
                        for (int k = 0; k < 8; k++)
                        {
                            ushort s = nb[n].GetSegment(k);
                            if (s != 0 && !cut.Contains(s)) { looseIds.Add(0); loosePos.Add(nb[n].m_position); break; }
                        }
                    b.Append(",\"throat\":").Append(LayThroat(throatLines, endIds, ends, looseIds, loosePos, true));
                }
                AppendNotes(b, notes);
                return b.Append("}").ToString();
            }

            // 1. take out the line along the station
            Dictionary<ushort, string> loosePrefab = new Dictionary<ushort, string>();
            foreach (ushort s in cut)
                nm.ReleaseSegment(s, true);
            List<ushort> loose = new List<ushort>();
            foreach (ushort n in touched.Keys)
            {
                if ((nb[n].m_flags & NetNode.Flags.Created) == 0) continue;
                if (nb[n].CountSegments() == 0) { nm.ReleaseNode(n); continue; }
                loose.Add(n);
                for (int k = 0; k < 8; k++)
                {
                    ushort s = nb[n].GetSegment(k);
                    if (s != 0 && sb[s].Info != null) { loosePrefab[n] = sb[s].Info.name; break; }
                }
            }

            // 2. the building and its sub-buildings
            SimulationManager sm = SimulationManager.instance;
            BuildingManager bm = BuildingManager.instance;
            ushort building;
            if (!bm.CreateBuilding(out building, ref sm.m_randomizer, info, pos, angle, 0, sm.m_currentBuildIndex))
                return Fail("the game would not create the building (removed " + cut.Count + " pieces of line first)");
            sm.m_currentBuildIndex++;
            Building[] bb = bm.m_buildings.m_buffer;
            if (info.m_fixedHeight) bb[building].m_flags |= Building.Flags.FixedHeight;
            List<ushort> parts = new List<ushort>();
            parts.Add(building);
            if (info.m_subBuildings != null)
            {
                ushort prev = building;
                foreach (BuildingInfo.SubInfo sub in info.m_subBuildings)
                {
                    if (sub == null || sub.m_buildingInfo == null) continue;
                    Vector3 sp = pos + Turn(angle, sub.m_position);
                    sp.y = pos.y + sub.m_position.y;
                    float sa = angle + sub.m_angle * Mathf.Deg2Rad;
                    ushort sid;
                    if (!bm.CreateBuilding(out sid, ref sm.m_randomizer, sub.m_buildingInfo, sp, sa, 0, sm.m_currentBuildIndex))
                    { notes.Add("sub-building " + sub.m_buildingInfo.name + " not created"); continue; }
                    sm.m_currentBuildIndex++;
                    if (sub.m_fixedHeight) bb[sid].m_flags |= Building.Flags.FixedHeight;
                    bb[prev].m_subBuilding = sid;
                    bb[sid].m_parentBuilding = prev;
                    bb[sid].m_flags |= Building.Flags.Untouchable;
                    prev = sid;
                    parts.Add(sid);
                }
            }

            // 3. the station's open track ends: its own train nodes with one segment
            List<ushort> stationEnds = new List<ushort>();
            foreach (ushort part in parts)
            {
                int guard = 0;
                for (ushort n = bb[part].m_netNode; n != 0 && guard < 32768; n = nb[n].m_nextBuildingNode, guard++)
                    if (IsTrainNet(nb[n].Info) && nb[n].CountSegments() == 1)
                    {
                        // a buffer stop is inside the lot; an open end is near where we expect one
                        bool open = false;
                        foreach (Vector3 e in ends) open |= (e - nb[n].m_position).sqrMagnitude < 9f;
                        if (open) stationEnds.Add(n);
                    }
            }
            if (stationEnds.Count == 0) notes.Add("found none of the station's open track ends among its nodes");

            // 4. join each open end to the nearest loose end of the line on its side
            b.Append(",\"building\":").Append(building).Append(",\"parts\":[");
            for (int k = 0; k < parts.Count; k++) b.Append(k > 0 ? "," : "").Append(parts[k]);
            if (joinMode == "throat")
            {
                // or lay the throat the planner worked out, from the station's open ends to the line
                List<Vector3> endPos = new List<Vector3>(), loosePos = new List<Vector3>();
                List<ushort> looseLive = new List<ushort>();
                foreach (ushort se in stationEnds) endPos.Add(nb[se].m_position);
                foreach (ushort ln in loose)
                    if ((nb[ln].m_flags & NetNode.Flags.Created) != 0) { looseLive.Add(ln); loosePos.Add(nb[ln].m_position); }
                b.Append("],\"joins\":[],\"throat\":").Append(LayThroat(throatLines, stationEnds, endPos, looseLive, loosePos, false));
                if (cut.Count == 0) notes.Add("no railway ran along the station here");
                AppendNotes(b, notes);
                return b.Append("}").ToString();
            }
            b.Append("],\"joins\":[");
            float midAlong = (along0 + along1) * 0.5f;
            // first pair each open end with its loose end, then (joins=one) keep only the nearest
            // open end for each loose end
            List<ushort> pairS = new List<ushort>(), pairL = new List<ushort>();
            List<float> pairD = new List<float>();
            foreach (ushort se in stationEnds)
            {
                Vector3 sp = nb[se].m_position;
                float sAlong = Vector3.Dot(sp - T, d) - midAlong;
                ushort best = 0; float bestD = float.MaxValue;
                foreach (ushort ln in loose)
                {
                    if ((nb[ln].m_flags & NetNode.Flags.Created) == 0) continue;
                    float lAlong = Vector3.Dot(nb[ln].m_position - T, d) - midAlong;
                    if (lAlong * sAlong <= 0 || Mathf.Abs(lAlong) < Mathf.Abs(sAlong) - 1f) continue;   // same side, further out
                    float dist = (nb[ln].m_position - sp).magnitude;
                    if (dist < bestD) { bestD = dist; best = ln; }
                }
                if (best == 0) { notes.Add("no loose end of the line beyond the station end at " + V(sp)); continue; }
                pairS.Add(se); pairL.Add(best); pairD.Add(bestD);
            }
            bool firstJoin = true;
            for (int k = 0; k < pairS.Count; k++)
            {
                ushort se = pairS[k], best = pairL[k];
                float bestD = pairD[k];
                if (joinMode == "one")
                {
                    bool nearer = false;
                    for (int m = 0; m < pairS.Count; m++)
                        if (m != k && pairL[m] == best && (pairD[m] < bestD || (pairD[m] == bestD && m < k))) nearer = true;
                    if (nearer) { notes.Add("open end at " + V(nb[se].m_position) + " left unjoined (joins=one)"); continue; }
                }
                string piece = loosePrefab.ContainsKey(best) ? loosePrefab[best] : "Train Track";
                if (piece.IndexOf("Tunnel", StringComparison.OrdinalIgnoreCase) >= 0 || piece.IndexOf("Slope", StringComparison.OrdinalIgnoreCase) >= 0
                    || piece.IndexOf("Station", StringComparison.OrdinalIgnoreCase) >= 0)
                    piece = "Train Track";
                string err;
                int made = JoinTrack(se, best, piece, out err);
                if (!firstJoin) b.Append(",");
                firstJoin = false;
                b.Append("{\"stationNode\":").Append(se).Append(",\"lineNode\":").Append(best)
                 .Append(",\"length\":").Append(F(bestD)).Append(",\"piece\":").Append(Q(piece))
                 .Append(",\"pieces\":").Append(made).Append(",\"error\":").Append(Q(err)).Append("}");
            }
            b.Append("]");
            if (cut.Count == 0) notes.Add("no railway ran along the station here, so nothing was joined");
            AppendNotes(b, notes);
            return b.Append("}").ToString();
        }

        static void AppendNotes(StringBuilder b, List<string> notes)
        {
            b.Append(",\"notes\":[");
            for (int k = 0; k < notes.Count; k++) b.Append(k > 0 ? "," : "").Append(Q(notes[k]));
            b.Append("]");
        }

        static Vector3 Bezier3Point(Vector3 a, Vector3 b, Vector3 c, Vector3 d, float t)
        {
            float u = 1 - t;
            return a * (u * u * u) + b * (3 * u * u * t) + c * (3 * u * t * t) + d * (t * t * t);
        }

        static Vector3 Bezier3Tangent(Vector3 a, Vector3 b, Vector3 c, Vector3 d, float t)
        {
            float u = 1 - t;
            return (b - a) * (3 * u * u) + (c - b) * (6 * u * t) + (d - c) * (3 * t * t);
        }

        // Lay track from node s to node l, leaving each along the opposite of its one existing
        // segment so the curve meets both smoothly. Returns the number of pieces made.
        static int JoinTrack(ushort s, ushort l, string pieceName, out string err)
        {
            err = null;
            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            NetSegment[] sb = nm.m_segments.m_buffer;
            NetInfo info = PrefabCollection<NetInfo>.FindLoaded(pieceName);
            if (info == null) { err = "no prefab " + pieceName; return 0; }
            Vector3 S = nb[s].m_position, L = nb[l].m_position;
            float len = (L - S).magnitude;
            if (len < 0.5f) { err = "ends are on top of each other"; return 0; }
            Vector3 sd = OutOf(s), ld = OutOf(l);
            Vector3 chord = (L - S); chord.y = 0; chord.Normalize();
            if (sd == Vector3.zero) sd = chord;
            if (ld == Vector3.zero) ld = -chord;
            float k = len * 0.35f;
            Vector3 b1 = S + sd * k, b2 = L + ld * k;
            b1.y = S.y; b2.y = L.y;
            int pieces = Mathf.Max(1, Mathf.CeilToInt(len / StationJoinPiece));
            ushort prev = s;
            int made = 0;
            for (int i = 1; i <= pieces; i++)
            {
                float t0 = (i - 1) / (float)pieces, t1 = i / (float)pieces;
                ushort next;
                if (i == pieces) next = l;
                else
                {
                    Vector3 p = Bezier3Point(S, b1, b2, L, t1);
                    if (!nm.CreateNode(out next, ref sm.m_randomizer, info, p, sm.m_currentBuildIndex))
                    { err = "node not created"; return made; }
                    sm.m_currentBuildIndex++;
                    float h = p.y - Ground(p.x, p.z);
                    NetNode.Flags f = nb[next].m_flags & ~(NetNode.Flags.Underground | NetNode.Flags.OnGround);
                    if (info.name == "Train Track") f |= NetNode.Flags.OnGround;
                    nb[next].m_flags = f;
                    nb[next].m_elevation = (byte)Mathf.Clamp(Mathf.RoundToInt(Mathf.Abs(h)), 0, 255);
                    nm.UpdateNode(next);
                }
                Vector3 da = Bezier3Tangent(S, b1, b2, L, t0); da.y = 0; da.Normalize();
                Vector3 db = -Bezier3Tangent(S, b1, b2, L, t1); db.y = 0; db.Normalize();
                ushort seg;
                if (!nm.CreateSegment(out seg, ref sm.m_randomizer, info, prev, next, da, db,
                                      sm.m_currentBuildIndex, sm.m_currentBuildIndex, false))
                { err = "segment not created"; return made; }
                sm.m_currentBuildIndex++;
                made++;
                prev = next;
            }
            return made;
        }

        // Lay a station throat (joins=throat), worked out by scripts/throat.py. Its lines:
        //   E key x z                               an existing node: the station open end or loose
        //                                           line end nearest x z, within 4 m
        //   N key x y z                             a new Train Track node
        //   S keyA keyB invert sdx sdz edx edz      a Train Track piece from A to B, leaving A along
        //                                           (sdx, sdz) and B along (edx, edz), flat
        // E lines resolve against the station's open ends (ends, positions endPos) and the line's
        // loose ends (loose, loosePos); each may be used once. With dry, ids are 0 and only the
        // matching is checked. Answers a JSON object with what was made and any errors.
        static string LayThroat(string[] lines, List<ushort> ends, List<Vector3> endPos, List<ushort> loose,
                                List<Vector3> loosePos, bool dry)
        {
            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            NetInfo info = PrefabCollection<NetInfo>.FindLoaded("Train Track");
            Dictionary<string, ushort> ids = new Dictionary<string, ushort>();
            Dictionary<string, bool> known = new Dictionary<string, bool>();
            List<ushort> candId = new List<ushort>();
            List<Vector3> candPos = new List<Vector3>();
            candId.AddRange(ends); candPos.AddRange(endPos);
            candId.AddRange(loose); candPos.AddRange(loosePos);
            bool[] used = new bool[candId.Count];
            List<string> errors = new List<string>();
            StringBuilder resolved = new StringBuilder();
            int madeNodes = 0, madeSegs = 0, plannedNodes = 0, plannedSegs = 0;
            if (info == null) errors.Add("no prefab Train Track");
            for (int li = 0; li < lines.Length && info != null; li++)
            {
                string line = lines[li].Trim();
                if (line.Length == 0) continue;
                string[] p = line.Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                try
                {
                    if (p[0] == "E")
                    {
                        float ex = P(p[2]), ez = P(p[3]);
                        int best = -1; float bestD = 16f;           // 4 m, squared
                        for (int k = 0; k < candPos.Count; k++)
                        {
                            if (used[k]) continue;
                            float ddx = candPos[k].x - ex, ddz = candPos[k].z - ez, d2 = ddx * ddx + ddz * ddz;
                            if (d2 < bestD) { bestD = d2; best = k; }
                        }
                        if (best < 0) { errors.Add("line " + li + ": no open end or loose end within 4 m of " + p[2] + " " + p[3]); continue; }
                        used[best] = true;
                        ids[p[1]] = candId[best];
                        known[p[1]] = true;
                        if (resolved.Length > 0) resolved.Append(",");
                        resolved.Append(Q(p[1])).Append(":").Append(candId[best]);
                    }
                    else if (p[0] == "N")
                    {
                        plannedNodes++;
                        known[p[1]] = true;
                        if (dry) continue;
                        Vector3 pos = new Vector3(P(p[2]), P(p[3]), P(p[4]));
                        ushort id;
                        if (!nm.CreateNode(out id, ref sm.m_randomizer, info, pos, sm.m_currentBuildIndex))
                        { errors.Add("line " + li + ": node not created"); continue; }
                        sm.m_currentBuildIndex++;
                        float h = pos.y - Ground(pos.x, pos.z);
                        NetNode.Flags f = nb[id].m_flags & ~(NetNode.Flags.Underground | NetNode.Flags.OnGround);
                        nb[id].m_flags = f | NetNode.Flags.OnGround;
                        nb[id].m_elevation = (byte)Mathf.Clamp(Mathf.RoundToInt(Mathf.Abs(h)), 0, 255);
                        nm.UpdateNode(id);
                        ids[p[1]] = id;
                        madeNodes++;
                    }
                    else if (p[0] == "S")
                    {
                        plannedSegs++;
                        if (!known.ContainsKey(p[1]) || !known.ContainsKey(p[2]))
                        { errors.Add("line " + li + ": unknown node " + (known.ContainsKey(p[1]) ? p[2] : p[1])); continue; }
                        if (dry) continue;
                        ushort a, z;
                        if (!ids.TryGetValue(p[1], out a) || !ids.TryGetValue(p[2], out z))
                        { errors.Add("line " + li + ": a node of this piece was not made"); continue; }
                        bool invert = p[3] == "1";
                        Vector3 sd = new Vector3(P(p[4]), 0, P(p[5])).normalized;
                        Vector3 ed = new Vector3(P(p[6]), 0, P(p[7])).normalized;
                        ushort seg;
                        if (!nm.CreateSegment(out seg, ref sm.m_randomizer, info, a, z, sd, ed,
                                              sm.m_currentBuildIndex, sm.m_currentBuildIndex, invert))
                        { errors.Add("line " + li + ": segment not created"); continue; }
                        sm.m_currentBuildIndex++;
                        madeSegs++;
                    }
                    else errors.Add("line " + li + ": unknown kind " + p[0]);
                }
                catch (Exception e) { errors.Add("line " + li + ": " + e.Message); }
            }
            StringBuilder b = new StringBuilder("{\"dry\":" + (dry ? "true" : "false")
                + ",\"plannedNodes\":" + plannedNodes + ",\"plannedSegments\":" + plannedSegs
                + ",\"nodes\":" + madeNodes + ",\"segments\":" + madeSegs
                + ",\"resolved\":{" + resolved + "},\"errors\":[");
            for (int k = 0; k < errors.Count && k < 100; k++) b.Append(k > 0 ? "," : "").Append(Q(errors[k]));
            return b.Append("]}").ToString();
        }

        // the direction leaving a node away from its one segment, flat
        static Vector3 OutOf(ushort node)
        {
            NetManager nm = NetManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            for (int k = 0; k < 8; k++)
            {
                ushort s = nb[node].GetSegment(k);
                if (s == 0) continue;
                Vector3 v = -SegDirAt(ref nm.m_segments.m_buffer[s], node);
                v.y = 0;
                return v.sqrMagnitude > 0 ? v.normalized : Vector3.zero;
            }
            return Vector3.zero;
        }

        // buildingsnear x z r
        //     Every top-level building (not a sub-building) whose position lies within r metres
        //     of x z: id, prefab name and position, so a station placed earlier can be found
        //     for stationremove.
        public static void Cmd_buildingsnear(string[] args, string[] lines, string outPath)
        {
            float x, z, r;
            try
            {
                x = float.Parse(args[0], CultureInfo.InvariantCulture);
                z = float.Parse(args[1], CultureInfo.InvariantCulture);
                r = float.Parse(args[2], CultureInfo.InvariantCulture);
            }
            catch (Exception) { Answer(outPath, Fail("buildingsnear x z r")); return; }
            try
            {
                BuildingManager bm = BuildingManager.instance;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                bool first = true;
                for (int i = 1; i < bm.m_buildings.m_size; i++)
                {
                    Building bd = bm.m_buildings.m_buffer[i];
                    if ((bd.m_flags & Building.Flags.Created) == 0 || bd.m_parentBuilding != 0) continue;
                    float dx = bd.m_position.x - x, dz = bd.m_position.z - z;
                    if (dx * dx + dz * dz > r * r) continue;
                    b.Append(first ? "" : ",").Append("{\"id\":").Append(i).Append(",\"name\":")
                     .Append(Q(bd.Info != null ? bd.Info.name : null)).Append(",\"x\":")
                     .Append(bd.m_position.x.ToString("0.0", CultureInfo.InvariantCulture)).Append(",\"z\":")
                     .Append(bd.m_position.z.ToString("0.0", CultureInfo.InvariantCulture)).Append("}");
                    first = false;
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // stationremove id
        public static void Cmd_stationremove(string[] args, string[] lines, string outPath)
        {
            ushort id;
            try { id = ushort.Parse(args[0], CultureInfo.InvariantCulture); }
            catch (Exception) { Answer(outPath, Fail("stationremove id")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    BuildingManager bm = BuildingManager.instance;
                    if ((bm.m_buildings.m_buffer[id].m_flags & Building.Flags.Created) == 0) { Answer(outPath, Fail("no building " + id)); return; }
                    string name = bm.m_buildings.m_buffer[id].Info != null ? bm.m_buildings.m_buffer[id].Info.name : null;
                    // sub-buildings first, from the end of the chain
                    List<ushort> chain = new List<ushort>();
                    for (ushort s = bm.m_buildings.m_buffer[id].m_subBuilding; s != 0 && chain.Count < 64; s = bm.m_buildings.m_buffer[s].m_subBuilding)
                        chain.Add(s);
                    for (int k = chain.Count - 1; k >= 0; k--)
                        if ((bm.m_buildings.m_buffer[chain[k]].m_flags & Building.Flags.Created) != 0) bm.ReleaseBuilding(chain[k]);
                    bm.ReleaseBuilding(id);
                    Answer(outPath, "{\"ok\":true,\"removed\":" + id + ",\"name\":" + Q(name) + ",\"subBuildings\":" + chain.Count + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
