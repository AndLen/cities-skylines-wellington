// Commands for services and landmarks in a saved city: list the service buildings the game
// has, place one beside a road, and take them away again. See Handlers.cs for how commands
// arrive. scripts/game.py sends them (serviceinfo), and scripts/make_services.py works out
// where each of Wellington's schools, hospitals, fire and police stations, parks and landmarks goes and sends
// service and serviceremove.
//
//   serviceinfo [text]
//       Every building a player can place that is not zoned, a road or a transport station:
//       its name, the title the game shows, its AI, service, sub-service and level, its size in
//       cells, how it is placed, the DLC it needs, whether it is custom content (a Workshop
//       asset), whether it builds as a network (WorksAsNet) and whether it is only a
//       sub-building of another. The text, if given, filters on the name.
//
//   service x z angle [dry] [force] [clear]
//   <prefab name on the second line>
//       Places the building with its centre at x z and the game's angle (radians; the front,
//       where the road goes, faces (-sin angle, cos angle)), at the height the game's own tool
//       would use. First it checks the lot as the building tool does, roughly: inside the
//       bought tiles (GameAreaManager.QuadOutOfArea), not on water, clear of roads and rails
//       (any piece whose centreline comes within its half width of the lot, leaving out tunnels
//       and pieces well above it) and of other buildings. It also finds the road the building
//       will use: the nearest road with a pavement, at ground level, within 16 m of the point
//       4 m in front of the lot, as PlayerBuildingAI.FindRoadAccess looks for one.
//       Anything in the way refuses the placement, unless:
//         clear   knocks down the buildings in the way that the building tool would (zoned,
//                 abandoned and the like; not services, historical or untouchable ones)
//         force   places it whatever is in the way
//       dry works it all out and changes nothing.
//
//   serviceremove
//   <id><tab><prefab name> on each following line
//       Releases each building and its sub-buildings, if the building with that id is still
//       there and still that prefab (the game reuses ids).
//
// From the game's code (BuildingTool.CreateBuilding, CheckSpaceImpl, Building.
// CalculateSidewalkPosition, PlayerBuildingAI.CheckRoadAccess):
//   - The tool's lot is the building's cells, 8 m each, centred on its position, its x axis
//     along (cos a, sin a) and its depth along (sin a, -cos a), with the front edge at
//     position + length * 4 * (-sin a, cos a). The tool checks a quad 0.8 m smaller each way
//     for roadside buildings, which is what this does too.
//   - The tool makes the building with BuildingManager.CreateBuilding, marks it FixedHeight if
//     the asset says so, and then each sub-building at its offset and angle, chained by
//     m_subBuilding and m_parentBuilding and marked Untouchable. Station placement
//     (Handlers_Stations.cs) does the same.
//   - Once a building exists, the game finds its road itself (CheckRoadAccess), levels the
//     ground under the lot if the asset flattens terrain, and takes the zoning off the cells
//     under it (Building.UpdateBuilding calls ZoneManager.UpdateBlocks).
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using ColossalFramework;
using ColossalFramework.Globalization;
using ColossalFramework.Math;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const float ServiceShrink = 0.8f;        // the tool's check is this much inside the lot
        const float ServiceRoadReach = 16f;      // furthest a usable road may be from the access point

        static readonly string[] ServiceSkip = {
            "None", "Residential", "Commercial", "Industrial", "Office", "Road", "Natural", "Vehicles", "Citizen" };

        static bool ServiceWanted(BuildingInfo info)
        {
            if (info == null || info.m_class == null || info.m_buildingAI == null) return false;
            if (Array.IndexOf(ServiceSkip, info.m_class.m_service.ToString()) >= 0) return false;
            if (info.m_buildingAI is PrivateBuildingAI) return false;
            // transport stations and depots are for the station command
            if (info.m_class.m_service == ItemClass.Service.PublicTransport) return false;
            return true;
        }

        // serviceinfo [text]
        public static void Cmd_serviceinfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                string filter = string.Join(" ", args);
                // names used as sub-buildings of others
                Dictionary<string, bool> subs = new Dictionary<string, bool>();
                int n = PrefabCollection<BuildingInfo>.LoadedCount();
                for (uint i = 0; i < n; i++)
                {
                    BuildingInfo info = PrefabCollection<BuildingInfo>.GetLoaded(i);
                    if (info == null || info.m_subBuildings == null) continue;
                    foreach (BuildingInfo.SubInfo s in info.m_subBuildings)
                        if (s != null && s.m_buildingInfo != null) subs[s.m_buildingInfo.name] = true;
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                bool first = true;
                for (uint i = 0; i < n; i++)
                {
                    BuildingInfo info = PrefabCollection<BuildingInfo>.GetLoaded(i);
                    if (!ServiceWanted(info)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    string title = null;
                    try { if (Locale.Exists("BUILDING_TITLE", info.name)) title = Locale.Get("BUILDING_TITLE", info.name); }
                    catch (Exception) { title = null; }
                    bool net = false;
                    try { net = info.m_buildingAI.WorksAsNet(); } catch (Exception) { net = false; }
                    if (!first) b.Append(",");
                    first = false;
                    b.Append("{\"name\":").Append(Q(info.name))
                     .Append(",\"title\":").Append(Q(title))
                     .Append(",\"ai\":").Append(Q(info.m_buildingAI.GetType().Name))
                     .Append(",\"service\":").Append(Q(info.m_class.m_service.ToString()))
                     .Append(",\"subService\":").Append(Q(info.m_class.m_subService.ToString()))
                     .Append(",\"level\":").Append(Q(info.m_class.m_level.ToString()))
                     .Append(",\"width\":").Append(info.m_cellWidth)
                     .Append(",\"length\":").Append(info.m_cellLength)
                     .Append(",\"placement\":").Append(Q(info.m_placementMode.ToString()))
                     .Append(",\"dlc\":").Append(Q(info.m_requiredExpansion + "/" + info.m_requiredModderPack1 + "/" + info.m_requiredModderPack2))
                     .Append(",\"custom\":").Append(info.m_isCustomContent ? "true" : "false")
                     .Append(",\"worksAsNet\":").Append(net ? "true" : "false")
                     .Append(",\"subBuilding\":").Append(subs.ContainsKey(info.name) ? "true" : "false")
                     .Append(",\"subBuildings\":").Append(info.m_subBuildings != null ? info.m_subBuildings.Length : 0)
                     .Append(",\"fixedHeight\":").Append(info.m_fixedHeight ? "true" : "false")
                     .Append(",\"circular\":").Append(info.m_circular ? "true" : "false")
                     .Append("}");
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // service x z angle [dry] [force] [clear], prefab on line 2
        public static void Cmd_service(string[] args, string[] lines, string outPath)
        {
            float x, z, angle;
            bool dry = false, force = false, clear = false;
            string prefab = lines.Length > 1 ? lines[1].Trim() : "";
            try
            {
                if (args.Length < 3 || prefab.Length == 0)
                    throw new ArgumentException("service x z angle [dry] [force] [clear], prefab name on the next line");
                x = P(args[0]); z = P(args[1]); angle = P(args[2]);
                for (int i = 3; i < args.Length; i++)
                {
                    if (args[i] == "dry") dry = true;
                    else if (args[i] == "force") force = true;
                    else if (args[i] == "clear") clear = true;
                    else throw new ArgumentException("unknown option " + args[i]);
                }
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, PlaceService(prefab, x, z, angle, dry, force, clear)); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // the lot's corners, shrunk by s each way: a b c d as the tool's quad
        static Quad2 ServiceQuad(Vector3 pos, float angle, int width, int length, float s)
        {
            Vector2 ax = new Vector2(Mathf.Cos(angle), Mathf.Sin(angle)) * (width * 4f - s);
            Vector2 az = new Vector2(Mathf.Sin(angle), -Mathf.Cos(angle)) * (length * 4f - s);
            Vector2 c = new Vector2(pos.x, pos.z);
            Quad2 q = new Quad2();
            q.a = c - ax - az; q.b = c + ax - az; q.c = c + ax + az; q.d = c - ax + az;
            return q;
        }

        // a point's distance outside a lot (0 inside), in the lot's own frame
        static float OutsideLot(Vector3 p, Vector3 pos, float angle, float halfW, float halfL)
        {
            float dx = p.x - pos.x, dz = p.z - pos.z;
            float c = Mathf.Cos(angle), s = Mathf.Sin(angle);
            float lx = Mathf.Abs(dx * c + dz * s), lz = Mathf.Abs(dx * s - dz * c);
            float ox = Mathf.Max(0f, lx - halfW), oz = Mathf.Max(0f, lz - halfL);
            return Mathf.Sqrt(ox * ox + oz * oz);
        }

        // two lots overlap, by separating axes
        static bool QuadsOverlap(Quad2 p, Quad2 q)
        {
            Vector2[] A = { p.a, p.b, p.c, p.d }, B = { q.a, q.b, q.c, q.d };
            for (int pass = 0; pass < 2; pass++)
            {
                Vector2[] S = pass == 0 ? A : B;
                for (int i = 0; i < 4; i++)
                {
                    Vector2 e = S[(i + 1) % 4] - S[i];
                    Vector2 ax = new Vector2(-e.y, e.x);
                    float a0 = float.MaxValue, a1 = float.MinValue, b0 = float.MaxValue, b1 = float.MinValue;
                    foreach (Vector2 v in A) { float t = Vector2.Dot(ax, v); a0 = Mathf.Min(a0, t); a1 = Mathf.Max(a1, t); }
                    foreach (Vector2 v in B) { float t = Vector2.Dot(ax, v); b0 = Mathf.Min(b0, t); b1 = Mathf.Max(b1, t); }
                    if (a1 <= b0 || b1 <= a0) return false;
                }
            }
            return true;
        }

        // what the building tool would knock down without asking (BuildingTool.IsImportantBuilding, inverted)
        static bool ServiceClearable(ushort id)
        {
            Building bd = BuildingManager.instance.m_buildings.m_buffer[id];
            BuildingInfo info = bd.Info;
            if (info == null) return false;
            if (ItemClass.GetPublicServiceIndex(info.m_class.m_service) != -1 && !info.m_autoRemove
                && (bd.m_levelUpProgress != byte.MaxValue || (bd.m_flags & Building.Flags.Collapsed) == 0)) return false;
            if ((bd.m_flags & (Building.Flags.Historical | Building.Flags.Untouchable)) != 0) return false;
            if (bd.m_fireIntensity != 0) return false;
            return true;
        }

        static string PlaceService(string prefab, float x, float z, float angle, bool dry, bool force, bool clear)
        {
            BuildingInfo info = PrefabCollection<BuildingInfo>.FindLoaded(prefab);
            if (info == null) return Fail("no building prefab " + prefab);
            bool net = false;
            try { net = info.m_buildingAI.WorksAsNet(); } catch (Exception) { net = false; }
            if (net) return Fail(prefab + " is built as a network (WorksAsNet); this command makes only buildings");
            List<string> notes = new List<string>();
            List<string> blocked = new List<string>();

            Vector3 pos = new Vector3(x, 0, z);
            float minY, maxY, buildingY;
            Building.SampleBuildingHeight(pos, angle, info.m_cellWidth, info.m_cellLength, info, out minY, out maxY, out buildingY);
            pos.y = buildingY;
            float halfW = info.m_cellWidth * 4f - ServiceShrink, halfL = info.m_cellLength * 4f - ServiceShrink;
            Quad2 quad = ServiceQuad(pos, angle, info.m_cellWidth, info.m_cellLength, ServiceShrink);
            float top = buildingY + Mathf.Max(info.m_collisionHeight, 10f);

            // the tiles, the water
            bool outOfArea = false;
            try { outOfArea = GameAreaManager.instance.QuadOutOfArea(quad); } catch (Exception) { outOfArea = false; }
            if (outOfArea) blocked.Add("outside the bought tiles");
            if (TerrainManager.instance.HasWater(new Vector2(pos.x, pos.z))) blocked.Add("on water");

            // roads and rails across the lot
            NetManager nm = NetManager.instance;
            NetSegment[] sb = nm.m_segments.m_buffer;
            NetNode[] nb = nm.m_nodes.m_buffer;
            List<ushort> segs = new List<ushort>();
            float reach = Mathf.Sqrt(halfW * halfW + halfL * halfL);
            for (int i = 1; i < sb.Length; i++)
            {
                if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo ni = sb[i].Info;
                if (ni == null || ni.m_netAI == null) continue;
                if (ni.m_netAI.IsUnderground()) continue;
                // transport lines (bus, train, ship routes) run stop to stop across blocks and the
                // building tool does not collide with them
                if (ni.m_netAI is TransportLineAI) continue;
                // water and sewage pipes lie under the ground (the pipe layer) and the building tool
                // builds over them, though WaterPipeAI does not say it is underground
                if (ni.m_netAI is WaterPipeAI) continue;
                Vector3 pa = nb[sb[i].m_startNode].m_position, pd = nb[sb[i].m_endNode].m_position;
                Vector3 mid = (pa + pd) * 0.5f;
                float span = Vector3.Distance(pa, pd) * 0.75f + ni.m_halfWidth + reach;
                if ((new Vector2(mid.x - pos.x, mid.z - pos.z)).sqrMagnitude > span * span) continue;
                Vector3 pb, pc;
                NetSegment.CalculateMiddlePoints(pa, sb[i].m_startDirection, pd, sb[i].m_endDirection, true, true, out pb, out pc);
                for (int k = 0; k <= 16; k++)
                {
                    Vector3 q = SvcBezier(pa, pb, pc, pd, k / 16f);
                    if (q.y > top || q.y < minY - 8f) continue;   // well over the building, or under it
                    if (OutsideLot(q, pos, angle, halfW, halfL) < ni.m_halfWidth) { segs.Add((ushort)i); break; }
                }
            }
            if (segs.Count > 0) blocked.Add(segs.Count + " road or rail pieces across the lot");

            // other buildings on the lot
            BuildingManager bm = BuildingManager.instance;
            Building[] bb = bm.m_buildings.m_buffer;
            List<ushort> clearable = new List<ushort>(), keep = new List<ushort>();
            for (int i = 1; i < bb.Length; i++)
            {
                if ((bb[i].m_flags & Building.Flags.Created) == 0) continue;
                BuildingInfo oi = bb[i].Info;
                if (oi == null || oi.m_buildingAI == null) continue;
                try { if (oi.IgnoreBuildingCollision()) continue; } catch (Exception) { }
                Vector3 op = bb[i].m_position;
                float orad = Mathf.Sqrt(bb[i].Width * bb[i].Width + bb[i].Length * bb[i].Length) * 4f;
                if ((new Vector2(op.x - pos.x, op.z - pos.z)).magnitude > orad + reach) continue;
                Quad2 oq = ServiceQuad(op, bb[i].m_angle, bb[i].Width, bb[i].Length, ServiceShrink);
                if (!QuadsOverlap(quad, oq)) continue;
                if (ServiceClearable((ushort)i)) clearable.Add((ushort)i); else keep.Add((ushort)i);
            }
            if (keep.Count > 0) blocked.Add(keep.Count + " buildings on the lot that the tool would not knock down");
            if (clearable.Count > 0 && !clear) blocked.Add(clearable.Count + " zoned or abandoned buildings on the lot (clear knocks them down)");

            // the road it will use
            Vector3 front = new Vector3(-Mathf.Sin(angle), 0, Mathf.Cos(angle));
            Vector3 access = pos + front * (info.m_cellLength * 4f + 4f);
            ushort road = 0; float roadD = float.MaxValue; string roadName = null;
            for (int i = 1; i < sb.Length; i++)
            {
                if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo ni = sb[i].Info;
                if (ni == null || ni.m_class == null || ni.m_netAI == null) continue;
                if (ni.m_class.m_service != ItemClass.Service.Road || !(ni.m_netAI is RoadBaseAI)) continue;
                if (ni.m_netAI.IsUnderground() || ni.m_netAI.IsOverground()) continue;
                if (!ni.m_hasPedestrianLanes || !(ni.m_hasForwardVehicleLanes || ni.m_hasBackwardVehicleLanes)) continue;
                Vector3 pa = nb[sb[i].m_startNode].m_position, pd = nb[sb[i].m_endNode].m_position;
                Vector3 mid = (pa + pd) * 0.5f;
                float span = Vector3.Distance(pa, pd) * 0.75f + ni.m_halfWidth + ServiceRoadReach;
                if ((new Vector2(mid.x - access.x, mid.z - access.z)).sqrMagnitude > span * span) continue;
                Vector3 pb, pc;
                NetSegment.CalculateMiddlePoints(pa, sb[i].m_startDirection, pd, sb[i].m_endDirection, true, true, out pb, out pc);
                for (int k = 0; k <= 16; k++)
                {
                    Vector3 q = SvcBezier(pa, pb, pc, pd, k / 16f);
                    float dd = (new Vector2(q.x - access.x, q.z - access.z)).magnitude - ni.m_halfWidth;
                    if (dd < roadD) { roadD = dd; road = (ushort)i; roadName = ni.name; }
                }
            }
            if (roadD > ServiceRoadReach) { road = 0; notes.Add("no road with a pavement within " + ServiceRoadReach + " m of the front; the building will say it has no road"); }

            bool would = blocked.Count == 0 || force;
            StringBuilder b = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false")
                + ",\"prefab\":" + Q(info.name) + ",\"position\":" + V(pos)
                + ",\"angle\":" + F(angle) + ",\"angleDegrees\":" + F(angle * Mathf.Rad2Deg)
                + ",\"cells\":[" + info.m_cellWidth + "," + info.m_cellLength + "]"
                + ",\"ground\":[" + F(minY) + "," + F(maxY) + "]"
                + ",\"outOfArea\":" + (outOfArea ? "true" : "false")
                + ",\"segments\":" + IdList(segs) + ",\"buildingsInTheWay\":" + IdList(keep)
                + ",\"clearable\":" + IdList(clearable));
            b.Append(",\"roadAccess\":{\"segment\":").Append(road).Append(",\"prefab\":").Append(Q(road != 0 ? roadName : null))
             .Append(",\"distance\":").Append(road != 0 ? F(Mathf.Max(0f, roadD)) : "null").Append("}");
            b.Append(",\"blocked\":[");
            for (int k = 0; k < blocked.Count; k++) b.Append(k > 0 ? "," : "").Append(Q(blocked[k]));
            b.Append("],\"wouldPlace\":").Append(would ? "true" : "false");

            if (dry || !would)
            {
                b.Append(",\"placed\":false");
                SvcNotes(b, notes);
                return b.Append("}").ToString();
            }

            // knock down what the tool would, then build
            List<ushort> cleared = new List<ushort>();
            if (clear)
                foreach (ushort id in clearable)
                    if ((bb[id].m_flags & Building.Flags.Created) != 0) { bm.ReleaseBuilding(id); cleared.Add(id); }
            if (force && blocked.Count > 0) notes.Add("placed with force over: " + string.Join("; ", blocked.ToArray()));

            SimulationManager sm = SimulationManager.instance;
            ushort building;
            if (!bm.CreateBuilding(out building, ref sm.m_randomizer, info, pos, angle, 0, sm.m_currentBuildIndex))
                return Fail("the game would not create the building" + (cleared.Count > 0 ? " (after knocking down " + cleared.Count + ")" : ""));
            sm.m_currentBuildIndex++;
            if (info.m_fixedHeight) bb[building].m_flags |= Building.Flags.FixedHeight;
            List<ushort> parts = new List<ushort>();
            parts.Add(building);
            if (info.m_subBuildings != null)
            {
                ushort prev = building;
                foreach (BuildingInfo.SubInfo sub in info.m_subBuildings)
                {
                    if (sub == null || sub.m_buildingInfo == null) continue;
                    Vector3 sp = pos + SvcTurn(angle, sub.m_position);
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
            try { CoverageManager.instance.CoverageUpdated(info.m_class.m_service, info.m_class.m_subService, info.m_class.m_level); }
            catch (Exception) { }
            b.Append(",\"placed\":true,\"building\":").Append(building)
             .Append(",\"parts\":").Append(IdList(parts)).Append(",\"cleared\":").Append(IdList(cleared));
            SvcNotes(b, notes);
            return b.Append("}").ToString();
        }

        static string IdList(List<ushort> ids)
        {
            StringBuilder b = new StringBuilder("[");
            for (int k = 0; k < ids.Count; k++) b.Append(k > 0 ? "," : "").Append(ids[k]);
            return b.Append("]").ToString();
        }

        // serviceremove, then "id<tab>prefab" lines
        public static void Cmd_serviceremove(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    BuildingManager bm = BuildingManager.instance;
                    Building[] bb = bm.m_buildings.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"results\":[");
                    int removed = 0;
                    bool first = true;
                    for (int li = 1; li < lines.Length; li++)
                    {
                        string line = lines[li].Trim('\r', '\n');
                        if (line.Trim().Length == 0) continue;
                        int tab = line.IndexOf('\t');
                        string idText = tab >= 0 ? line.Substring(0, tab) : line;
                        string want = tab >= 0 ? line.Substring(tab + 1).Trim() : null;
                        ushort id;
                        if (!first) b.Append(",");
                        first = false;
                        try { id = ushort.Parse(idText.Trim(), CultureInfo.InvariantCulture); }
                        catch (Exception) { b.Append("{\"building\":null,\"removed\":false,\"why\":").Append(Q("not an id: " + idText)).Append("}"); continue; }
                        b.Append("{\"building\":").Append(id);
                        if (id == 0 || id >= bb.Length || (bb[id].m_flags & Building.Flags.Created) == 0)
                        { b.Append(",\"removed\":false,\"missing\":true,\"why\":\"no such building now\"}"); continue; }
                        string name = bb[id].Info != null ? bb[id].Info.name : null;
                        if (want != null && name != want)
                        { b.Append(",\"removed\":false,\"missing\":true,\"why\":").Append(Q("building " + id + " is now " + name + ", not " + want)).Append("}"); continue; }
                        List<ushort> chain = new List<ushort>();
                        for (ushort s = bb[id].m_subBuilding; s != 0 && chain.Count < 64; s = bb[s].m_subBuilding) chain.Add(s);
                        for (int k = chain.Count - 1; k >= 0; k--)
                            if ((bb[chain[k]].m_flags & Building.Flags.Created) != 0) bm.ReleaseBuilding(chain[k]);
                        bm.ReleaseBuilding(id);
                        removed++;
                        b.Append(",\"removed\":true,\"name\":").Append(Q(name)).Append(",\"subBuildings\":").Append(chain.Count).Append("}");
                    }
                    Answer(outPath, b.Append("],\"removed\":").Append(removed).Append("}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // Own copies of the small helpers in Handlers_Stations.cs (Turn, AppendNotes,
        // Bezier3Point), so this file keeps compiling when the station stream changes those.
        // It still uses Q, Answer and Fail from Handlers.cs.
        static Vector3 SvcTurn(float a, Vector3 v)
        {
            float c = Mathf.Cos(a), s = Mathf.Sin(a);
            return new Vector3(v.x * c - v.z * s, v.y, v.x * s + v.z * c);
        }

        static void SvcNotes(StringBuilder b, List<string> notes)
        {
            b.Append(",\"notes\":[");
            for (int k = 0; k < notes.Count; k++) b.Append(k > 0 ? "," : "").Append(Q(notes[k]));
            b.Append("]");
        }

        static Vector3 SvcBezier(Vector3 a, Vector3 b, Vector3 c, Vector3 d, float t)
        {
            float u = 1 - t;
            return a * (u * u * u) + b * (3 * u * u * t) + c * (3 * u * t * t) + d * (t * t * t);
        }
    }
}
