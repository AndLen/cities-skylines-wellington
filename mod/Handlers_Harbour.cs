// Commands for the harbour, the ferries and the airport: list the game's harbour, ferry and
// airport buildings and the ship, ferry and airplane paths, place a building at the shore the
// way the building tool does, lay a path along a list of points (out to the map edge as an
// outside connection if asked), and take it all away again. See Handlers.cs for how commands
// arrive. scripts/game.py sends harbourinfo and harbourlist, and scripts/make_harbour.py works
// out where everything goes and sends the rest.
//
//   harbourinfo [text]
//       Every building that is a harbour, cargo harbour, ferry stop or depot, airport or airport
//       part, or that carries a ship dock or a runway of its own, with its size in cells, AI,
//       placement mode and offset, transport, connection offset and its own paths (every node in
//       the building's frame: x east, z north at angle 0; +z is the lot's back, which faces the
//       water at the shore). Then every network piece for ships, ferries, aircraft and runways.
//       The text, if given, filters on the name.
//
//   harbour x z [mode=shore|ground] [angle=DEG] [dx dz] [anchor=centre|runway] [side=left|right]
//           [join=NET] [joinmax=M] [dry]
//   <prefab name on the second line>
//       mode=shore (the default) does what the building tool does for a Shoreline building
//       (BuildingTool.SimulationStep with TerrainManager.GetShorePos): it finds the shore within
//       50 m of x z twice over, moves the building out by the asset's m_placementOffset, turns its
//       back to the water, sets its height, and asks the building's AI (CheckBuildPosition) what
//       the tool would say: ShoreNotFound, CannotConnect (no ship path it can reach over water),
//       HeightTooHigh and so on. Then it creates the building and its sub-buildings, unless the
//       AI said ShoreNotFound or dry was given.
//       mode=ground puts the lot's centre at x z turned by angle (degrees; the lot's x axis points
//       that way), or with anchor=runway lays the asset's own runway along dx dz with its middle
//       at x z, the lot on the given side of the runway.
//       join=NET lays a piece of that network (Ferry Path for a ferry stop) from each open end of
//       the building's own dock to the nearest node of NET within joinmax metres (400 if not
//       given), the way a player draws a ferry path from a stop. A ship harbour needs no join:
//       its dock links itself to the nearest ship path (ShipDockAI.UpdateLaneConnection).
//
//   harbourpath NET [outside=none|start|end|both] [height=surface|ground] [step=M] [snap=M] [dry] [force]
//   x z   (one point a line)
//       Lays NET (Ship Path, Ferry Path, Airplane Path, Airplane Runway, Airplane Taxiway ...)
//       through the points, splitting legs longer than step (96 m if not given), with smooth
//       directions at each point. An end within snap metres (4 if not given) of a node of the
//       same piece joins it. outside=end moves the last point just past the map edge and marks
//       it as an outside connection, the way NetTool does (see Handlers_Outside.cs); the
//       piece's AI then gives it its m_outsideConnection building. height=surface (the default)
//       puts the nodes on the water or the ground, whichever is higher, as ShipPathAI and
//       FlightPathAI keep them; height=ground puts them on the ground (runways and taxiways).
//       dry checks each leg against the water the way the path tool does (ShipPathAI.
//       CheckBuildPosition: every cell within 100 m of a ship path must be water, and within
//       the piece's half width for a ferry path) and changes nothing.
//       Without dry, a path that fails that check is not laid unless force is given.
//
//   harbourremove [b=ID,ID] [s=ID,ID] [n=ID,ID]
//       Releases the buildings (with their sub-buildings and own paths), segments and nodes
//       given. make_harbour.py --undo sends what --place made.
//
//   harbourlist
//       What the game has now: every harbour, ferry and airport building with the state of its
//       dock or runway ends (linked to a path or not), and the count of each kind of path piece
//       and outside connection.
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
        const float HbEdge = 8640f;

        // ---------------------------------------------------------------- what counts

        static string HbTransport(TransportInfo t)
        {
            if (t == null) return null;
            return t.m_transportType + "/" + t.m_vehicleType;
        }

        static bool HbWaterOrAir(TransportInfo t)
        {
            if (t == null) return false;
            string k = t.m_transportType.ToString() + " " + t.m_vehicleType.ToString();
            return k.IndexOf("Ship") >= 0 || k.IndexOf("Ferry") >= 0 || k.IndexOf("Airplane") >= 0 || k.IndexOf("Plane") >= 0
                || k.IndexOf("Blimp") >= 0 || k.IndexOf("Helicopter") >= 0 || k.IndexOf("Fishing") >= 0;
        }

        static bool HbPathNet(NetInfo n)
        {
            if (n == null) return false;
            if (n.m_netAI is ShipPathAI || n.m_netAI is FlightPathAI || n.m_netAI is RunwayAI || n.m_netAI is TaxiwayAI || n.m_netAI is ShipDockAI)
                return true;
            if (n.m_class == null) return false;
            ItemClass.Layer l = n.m_class.m_layer;
            return (l & (ItemClass.Layer.ShipPaths | ItemClass.Layer.AirplanePaths | ItemClass.Layer.FerryPaths)) != 0;
        }

        static bool HbBuilding(BuildingInfo info)
        {
            if (info == null) return false;
            BuildingAI ai = info.m_buildingAI;
            if (ai is HarborAI || ai is CargoHarborAI || ai is FishingHarborAI || ai is AirportBuildingAI || ai is AirportGateAI
                || ai is AirportCargoGateAI || ai is AirportAuxBuildingAI || ai is AirportEntranceAI || ai is PrivateAirportAI)
                return true;
            DepotAI depot = ai as DepotAI;
            if (depot != null && (HbWaterOrAir(depot.m_transportInfo) || HbWaterOrAir(depot.m_secondaryTransportInfo))) return true;
            CargoStationAI cargo = ai as CargoStationAI;
            if (cargo != null && (HbWaterOrAir(cargo.m_transportInfo) || HbWaterOrAir(cargo.m_transportInfo2))) return true;
            if (info.m_paths != null)
                foreach (BuildingInfo.PathInfo p in info.m_paths)
                    if (p != null && p.m_finalNetInfo != null && (p.m_finalNetInfo.m_netAI is ShipDockAI || p.m_finalNetInfo.m_netAI is RunwayAI))
                        return true;
            return false;
        }

        // the building frame: x along (cos a, sin a), z along (sin a, -cos a) (Building.CalculatePosition)
        static Vector3 HbOffset(float a, Vector3 off)
        {
            float c = Mathf.Cos(a), s = Mathf.Sin(a);
            return new Vector3(off.x * c + off.z * s, off.y, off.x * s - off.z * c);
        }

        // The frame sub-buildings are placed in: Matrix4x4.SetTRS(pos, Quaternion.AngleAxis(angle, Vector3.down))
        // .MultiplyPoint(sub.m_position) (BuildingTool, BuildingManager). Unlike CalculatePosition it keeps z's sign.
        static Vector3 HbSubOffset(float a, Vector3 off)
        {
            float c = Mathf.Cos(a), s = Mathf.Sin(a);
            return new Vector3(off.x * c - off.z * s, off.y, off.x * s + off.z * c);
        }

        class HbPath { public string Net; public string Ai; public List<Vector3> Nodes = new List<Vector3>(); }

        // The building's own paths and its sub-buildings', in the main building's own frame: a node L of the
        // list stands at pos + HbOffset(angle, L) when the building stands at pos turned by angle.
        // A sub-building stands at pos + HbSubOffset(angle, sub.m_position), turned by angle + sub.m_angle, and its
        // path node v at that + HbOffset(angle + sub angle, v). Since HbOffset(a, L) = HbSubOffset(a, L with z
        // flipped), that node's L is (sub.m_position + HbOffset(sub angle, v)) with z flipped.
        static List<HbPath> HbPaths(BuildingInfo info)
        {
            List<HbPath> all = new List<HbPath>();
            HbAddPaths(info, null, all);
            if (info.m_subBuildings != null)
                foreach (BuildingInfo.SubInfo sub in info.m_subBuildings)
                    if (sub != null && sub.m_buildingInfo != null)
                        HbAddPaths(sub.m_buildingInfo, sub, all);
            return all;
        }

        static void HbAddPaths(BuildingInfo info, BuildingInfo.SubInfo sub, List<HbPath> all)
        {
            if (info.m_paths == null) return;
            foreach (BuildingInfo.PathInfo p in info.m_paths)
            {
                if (p == null || p.m_nodes == null || p.m_nodes.Length < 2) continue;
                NetInfo n = p.m_finalNetInfo != null ? p.m_finalNetInfo : p.m_netInfo;
                if (n == null) continue;
                HbPath h = new HbPath();
                h.Net = n.name;
                h.Ai = n.m_netAI != null ? n.m_netAI.GetType().Name : null;
                foreach (Vector3 v in p.m_nodes)
                {
                    if (sub == null) { h.Nodes.Add(v); continue; }
                    Vector3 w = sub.m_position + HbOffset(sub.m_angle * Mathf.Deg2Rad, v);
                    h.Nodes.Add(new Vector3(w.x, w.y, -w.z));
                }
                all.Add(h);
            }
        }

        // The ends of the asset's paths of one AI kind: nodes that only one path touches.
        static List<Vector3> HbEnds(List<HbPath> paths, string ai)
        {
            List<Vector3> pts = new List<Vector3>();
            List<int> uses = new List<int>();
            foreach (HbPath h in paths)
            {
                if (h.Ai != ai) continue;
                for (int j = 0; j < h.Nodes.Count; j++)
                {
                    int found = -1;
                    for (int k = 0; k < pts.Count && found < 0; k++) if ((pts[k] - h.Nodes[j]).sqrMagnitude < 0.25f) found = k;
                    int add = (j == 0 || j == h.Nodes.Count - 1) ? 1 : 2;
                    if (found < 0) { pts.Add(h.Nodes[j]); uses.Add(add); } else uses[found] += add;
                }
            }
            List<Vector3> ends = new List<Vector3>();
            for (int i = 0; i < pts.Count; i++) if (uses[i] == 1) ends.Add(pts[i]);
            return ends;
        }

        // the two nodes of a kind of path furthest apart (a runway's ends)
        static bool HbAxis(List<HbPath> paths, string ai, out Vector3 a, out Vector3 b)
        {
            a = b = Vector3.zero;
            List<Vector3> pts = new List<Vector3>();
            foreach (HbPath h in paths) if (h.Ai == ai) pts.AddRange(h.Nodes);
            float best = -1f;
            for (int i = 0; i < pts.Count; i++)
                for (int j = i + 1; j < pts.Count; j++)
                {
                    Vector3 d = pts[j] - pts[i]; d.y = 0;
                    if (d.sqrMagnitude > best) { best = d.sqrMagnitude; a = pts[i]; b = pts[j]; }
                }
            return best > 0;
        }

        static Vector3 HbField(object o, string field)
        {
            if (o == null) return Vector3.zero;
            System.Reflection.FieldInfo f = o.GetType().GetField(field);
            if (f == null || f.FieldType != typeof(Vector3)) return Vector3.zero;
            return (Vector3)f.GetValue(o);
        }

        static string HbList(List<Vector3> v)
        {
            StringBuilder b = new StringBuilder("[");
            for (int i = 0; i < v.Count; i++) b.Append(i > 0 ? "," : "").Append(V(v[i]));
            return b.Append("]").ToString();
        }

        // ---------------------------------------------------------------- harbourinfo

        public static void Cmd_harbourinfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                string filter = string.Join(" ", args);
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                bool first = true;
                int n = PrefabCollection<BuildingInfo>.LoadedCount();
                for (uint i = 0; i < n; i++)
                {
                    BuildingInfo info = PrefabCollection<BuildingInfo>.GetLoaded(i);
                    if (info == null || !HbBuilding(info)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    b.Append(first ? "" : ",").Append(HbBuildingJson(info));
                    first = false;
                }
                b.Append("],\"nets\":[");
                first = true;
                int m = PrefabCollection<NetInfo>.LoadedCount();
                for (uint i = 0; i < m; i++)
                {
                    NetInfo info = PrefabCollection<NetInfo>.GetLoaded(i);
                    if (info == null || !HbPathNet(info)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    TransportInfo t = null;
                    BuildingInfo outside = null;
                    if (info.m_netAI is ShipPathAI) { t = ((ShipPathAI)info.m_netAI).m_transportInfo; outside = ((ShipPathAI)info.m_netAI).m_outsideConnection; }
                    else if (info.m_netAI is FlightPathAI) { t = ((FlightPathAI)info.m_netAI).m_transportInfo; outside = ((FlightPathAI)info.m_netAI).m_outsideConnection; }
                    else if (info.m_netAI is ShipDockAI) t = ((ShipDockAI)info.m_netAI).m_transportInfo;
                    b.Append(first ? "" : ",").Append("{\"name\":").Append(Q(info.name))
                     .Append(",\"ai\":").Append(Q(info.m_netAI != null ? info.m_netAI.GetType().Name : null))
                     .Append(",\"layer\":").Append(Q(info.m_class != null ? info.m_class.m_layer.ToString() : null))
                     .Append(",\"service\":").Append(Q(info.m_class != null ? info.m_class.m_service + "/" + info.m_class.m_subService : null))
                     .Append(",\"halfWidth\":").Append(F(info.m_halfWidth))
                     .Append(",\"fixedHeight\":").Append(info.m_useFixedHeight ? "true" : "false")
                     .Append(",\"transport\":").Append(Q(HbTransport(t)))
                     .Append(",\"outsideConnection\":").Append(Q(outside != null ? outside.name : null))
                     .Append("}");
                    first = false;
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        static string HbBuildingJson(BuildingInfo info)
        {
            BuildingAI ai = info.m_buildingAI;
            DepotAI depot = ai as DepotAI;
            CargoStationAI cargo = ai as CargoStationAI;
            TransportStationAI station = ai as TransportStationAI;
            TransportInfo t1 = depot != null ? depot.m_transportInfo : cargo != null ? cargo.m_transportInfo : null;
            TransportInfo t2 = depot != null ? depot.m_secondaryTransportInfo : cargo != null ? cargo.m_transportInfo2 : null;
            List<HbPath> paths = HbPaths(info);
            StringBuilder b = new StringBuilder("{\"name\":" + Q(info.name)
                + ",\"ai\":" + Q(ai != null ? ai.GetType().Name : null)
                + ",\"width\":" + info.m_cellWidth + ",\"length\":" + info.m_cellLength
                + ",\"placementMode\":" + Q(info.m_placementMode.ToString())
                + ",\"placementOffset\":" + F(info.m_placementOffset)
                + ",\"service\":" + Q(info.m_class != null ? info.m_class.m_service + "/" + info.m_class.m_subService : null)
                + ",\"transport\":" + Q(HbTransport(t1)) + ",\"secondTransport\":" + Q(HbTransport(t2))
                + ",\"lineInfo\":" + Q(station != null && station.m_transportLineInfo != null ? station.m_transportLineInfo.name : null)
                + ",\"connectionOffset\":" + V(HbField(ai, "m_connectionOffset"))
                + ",\"fixedHeight\":" + (info.m_fixedHeight ? "true" : "false")
                + ",\"subBuildings\":[");
            if (info.m_subBuildings != null)
                for (int k = 0; k < info.m_subBuildings.Length; k++)
                {
                    BuildingInfo.SubInfo s = info.m_subBuildings[k];
                    if (s == null) { b.Append(k > 0 ? "," : "").Append("null"); continue; }
                    // position and angle as the asset gives them, placed by HbSubOffset (z not flipped)
                    b.Append(k > 0 ? "," : "").Append("{\"name\":").Append(Q(s.m_buildingInfo != null ? s.m_buildingInfo.name : null))
                     .Append(",\"position\":").Append(V(s.m_position)).Append(",\"angle\":").Append(F(s.m_angle)).Append("}");
                }
            b.Append("],\"paths\":[");
            for (int k = 0; k < paths.Count; k++)
                b.Append(k > 0 ? "," : "").Append("{\"net\":").Append(Q(paths[k].Net)).Append(",\"ai\":").Append(Q(paths[k].Ai))
                 .Append(",\"nodes\":").Append(HbList(paths[k].Nodes)).Append("}");
            b.Append("],\"dockEnds\":").Append(HbList(HbEnds(paths, "ShipDockAI")));
            Vector3 ra, rb;
            if (HbAxis(paths, "RunwayAI", out ra, out rb) || HbAxis(paths, "AirportAreaRunwayAI", out ra, out rb))
                b.Append(",\"runway\":[").Append(V(ra)).Append(",").Append(V(rb)).Append("]");
            return b.Append("}").ToString();
        }

        // ---------------------------------------------------------------- harbour

        public static void Cmd_harbour(string[] args, string[] lines, string outPath)
        {
            float x, z, dx = 0f, dz = 0f, angleDeg = 0f, joinMax = 400f;
            string mode = "shore", anchor = "centre", side = "right", join = null;
            bool dry = false, haveDir = false;
            string prefab = lines.Length > 1 ? lines[1].Trim() : "";
            try
            {
                if (args.Length < 2 || prefab.Length == 0) throw new ArgumentException(
                    "harbour x z [mode=shore|ground] [angle=DEG] [dx dz] [anchor=centre|runway] [side=left|right] [join=NET] [joinmax=M] [dry], prefab on the next line");
                x = P(args[0]); z = P(args[1]);
                List<float> nums = new List<float>();
                for (int i = 2; i < args.Length; i++)
                {
                    string a = args[i];
                    float v;
                    if (a == "dry") dry = true;
                    else if (a.StartsWith("mode=")) mode = a.Substring(5);
                    else if (a.StartsWith("angle=")) angleDeg = P(a.Substring(6));
                    else if (a.StartsWith("anchor=")) anchor = a.Substring(7);
                    else if (a.StartsWith("side=")) side = a.Substring(5);
                    else if (a.StartsWith("join=")) join = a.Substring(5).Replace('_', ' ');
                    else if (a.StartsWith("joinmax=")) joinMax = P(a.Substring(8));
                    else if (float.TryParse(a, NumberStyles.Float, Inv, out v)) nums.Add(v);
                    else throw new ArgumentException("unknown option " + a);
                }
                if (nums.Count == 2) { dx = nums[0]; dz = nums[1]; haveDir = true; }
                else if (nums.Count != 0) throw new ArgumentException("give the direction as two numbers, dx dz");
                if (anchor == "runway" && !haveDir) throw new ArgumentException("anchor=runway needs the runway's direction dx dz");
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, HbPlace(prefab, x, z, mode, angleDeg, dx, dz, anchor, side, join, joinMax, dry)); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string HbPlace(string prefab, float x, float z, string mode, float angleDeg, float dx, float dz, string anchor,
                              string side, string join, float joinMax, bool dry)
        {
            BuildingInfo info = PrefabCollection<BuildingInfo>.FindLoaded(prefab);
            if (info == null) return Fail("no building prefab " + prefab);
            TerrainManager tm = TerrainManager.instance;
            List<string> notes = new List<string>();
            Vector3 pos = new Vector3(x, 0, z);
            float angle = angleDeg * Mathf.Deg2Rad, waterHeight = 0f;
            bool shoreFound = true;
            List<HbPath> paths = HbPaths(info);

            if (mode == "shore")
            {
                // BuildingTool.SimulationStep for a Shoreline building away from canals
                Vector3 p4, dir; float wh;
                shoreFound = tm.GetShorePos(pos, 50f, out p4, out dir, out wh);
                if (shoreFound)
                {
                    pos = p4;
                    shoreFound = tm.GetShorePos(pos, 50f, out p4, out dir, out wh);
                    if (shoreFound)
                    {
                        p4 += dir.normalized * info.m_placementOffset;
                        pos = p4;
                        angle = Mathf.Atan2(dir.x, -dir.z);
                        waterHeight = wh;
                    }
                }
                if (!shoreFound) notes.Add("no shore within 50 m of the point (is the sea filled? the shore is found from the water the game has now)");
            }
            else if (anchor == "runway")
            {
                Vector3 ra, rb;
                if (!HbAxis(paths, "RunwayAI", out ra, out rb) && !HbAxis(paths, "AirportAreaRunwayAI", out ra, out rb))
                    return Fail(prefab + " has no runway of its own");
                Vector3 d = new Vector3(dx, 0, dz).normalized;
                Vector3 left = new Vector3(-d.z, 0, d.x);
                Vector3 u = rb - ra; u.y = 0; u.Normalize();
                Vector3 mid = (ra + rb) * 0.5f; mid.y = 0;
                // the frame's turn that lays u along d, or along -d; keep the one that puts the lot on the side asked
                float baseA = Mathf.Atan2(d.z, d.x) - Mathf.Atan2(-u.z, u.x);   // HbOffset turns (x, z) by a with z flipped
                float best = float.MinValue;
                foreach (float a in new float[] { baseA, baseA + Mathf.PI })
                {
                    Vector3 p = new Vector3(x, 0, z) - HbOffset(a, mid);
                    Vector3 wu = HbOffset(a, rb) - HbOffset(a, ra); wu.y = 0;
                    if (Vector3.Dot(wu.normalized, d) < 0.99f && Vector3.Dot(wu.normalized, -d) < 0.99f)
                        notes.Add("runway turn check off by " + F(Mathf.Acos(Mathf.Clamp(Mathf.Abs(Vector3.Dot(wu.normalized, d)), -1f, 1f)) * Mathf.Rad2Deg) + " degrees");
                    float lat = Vector3.Dot(p - new Vector3(x, 0, z), left);
                    float score = side == "left" ? lat : -lat;
                    if (score > best) { best = score; angle = a; pos = p; }
                }
            }
            while (angle < 0) angle += 2 * Mathf.PI;
            while (angle >= 2 * Mathf.PI) angle -= 2 * Mathf.PI;

            float minY, maxY, buildingY;
            Building.SampleBuildingHeight(pos, angle, info.m_cellWidth, info.m_cellLength, info, out minY, out maxY, out buildingY);
            if (mode == "shore") { minY = Mathf.Min(waterHeight, minY); buildingY = Mathf.Max(pos.y, buildingY); }
            pos.y = buildingY;

            ToolBase.ToolErrors errors = ToolBase.ToolErrors.None;
            Segment3 conn = default(Segment3);
            try
            {
                int rate, cost;
                Vector3 cp = pos; float ca = angle;
                errors = info.m_buildingAI.CheckBuildPosition(0, ref cp, ref ca, waterHeight, 0f, ref conn, out rate, out cost);
                // the tool keeps what the AI changes (HarborAI snaps to canals, for one)
                if ((cp - pos).sqrMagnitude > 0.01f || Mathf.Abs(Mathf.DeltaAngle(ca * Mathf.Rad2Deg, angle * Mathf.Rad2Deg)) > 0.01f)
                {
                    notes.Add("the building's AI moved it " + F(Vector3.Distance(cp, pos)) + " m and turned it "
                              + F(Mathf.DeltaAngle(angle * Mathf.Rad2Deg, ca * Mathf.Rad2Deg)) + " degrees, as the tool would");
                    pos = cp; angle = ca;
                }
            }
            catch (Exception e) { notes.Add("the AI's placement check failed: " + e.Message); }
            if (mode == "shore" && shoreFound && buildingY <= waterHeight) errors |= ToolBase.ToolErrors.ShoreNotFound;
            if (!shoreFound) errors |= ToolBase.ToolErrors.ShoreNotFound;

            // where the lot's front (the road side, -z) and back meet the world
            Vector3 front = pos + HbOffset(angle, new Vector3(0, 0, -info.m_cellLength * 4f - 4f));
            Vector3 back = pos + HbOffset(angle, new Vector3(0, 0, info.m_cellLength * 4f));
            float roadDist; string roadName;
            HbNearestRoad(front, out roadDist, out roadName);

            StringBuilder b = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false")
                + ",\"prefab\":" + Q(info.name) + ",\"mode\":" + Q(mode)
                + ",\"position\":" + V(pos) + ",\"angle\":" + F(angle) + ",\"angleDegrees\":" + F(angle * Mathf.Rad2Deg)
                + ",\"size\":[" + info.m_cellWidth + "," + info.m_cellLength + "]"
                + ",\"waterHeight\":" + F(waterHeight) + ",\"ground\":[" + F(minY) + "," + F(maxY) + "]"
                + ",\"errors\":" + Q(errors.ToString())
                + ",\"connection\":[" + V(conn.a) + "," + V(conn.b) + "]"
                + ",\"front\":" + V(front) + ",\"back\":" + V(back)
                + ",\"frontWater\":" + (tm.HasWater(new Vector2(front.x, front.z)) ? "true" : "false")
                + ",\"backWater\":" + (tm.HasWater(new Vector2(back.x, back.z)) ? "true" : "false")
                + ",\"road\":{\"distance\":" + F(roadDist) + ",\"piece\":" + Q(roadName) + "}");
            if (roadDist > 12f) notes.Add("no road within 12 m of the lot's front (nearest " + F(roadDist) + " m): draw one to it");

            notes.Add("not checked: overlap with roads, paths and other buildings (the tool's CheckSpace), and the sub-buildings' own placement checks");
            bool refuse = (errors & ToolBase.ToolErrors.ShoreNotFound) != 0;
            if (dry || refuse)
            {
                if (refuse && !dry) notes.Add("not placed: the building tool would not find the shore here");
                AppendHbNotes(b, notes);
                return b.Append("}").ToString();
            }

            // the building and its sub-buildings, as the building tool makes them
            SimulationManager sm = SimulationManager.instance;
            BuildingManager bm = BuildingManager.instance;
            ushort building;
            if (!bm.CreateBuilding(out building, ref sm.m_randomizer, info, pos, angle, 0, sm.m_currentBuildIndex))
                return Fail("the game would not create the building");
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
                    Vector3 sp = pos + HbSubOffset(angle, sub.m_position);   // not CalculatePosition's frame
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
            b.Append(",\"building\":").Append(building).Append(",\"parts\":[");
            for (int k = 0; k < parts.Count; k++) b.Append(k > 0 ? "," : "").Append(parts[k]);
            b.Append("]");

            // the building's own dock ends, joined to the nearest node of the join network
            NetManager nm = NetManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            List<ushort> docks = new List<ushort>();
            foreach (ushort part in parts)
            {
                int guard = 0;
                for (ushort n = bb[part].m_netNode; n != 0 && guard < 32768; n = nb[n].m_nextBuildingNode, guard++)
                    if (nb[n].Info != null && nb[n].Info.m_netAI is ShipDockAI && nb[n].CountSegments() == 1) docks.Add(n);
            }
            List<ushort> joinNodes = new List<ushort>(), joinSegs = new List<ushort>();
            if (join != null)
            {
                NetInfo jinfo = PrefabCollection<NetInfo>.FindLoaded(join);
                if (jinfo == null) notes.Add("no network piece " + join + " to join the dock with");
                else foreach (ushort d in docks)
                    {
                        ushort to = HbNearestNode(jinfo, nb[d].m_position, joinMax, d);
                        if (to == 0) { notes.Add("no " + join + " node within " + F(joinMax) + " m of dock end " + d); continue; }
                        string err = HbLay(jinfo, d, to, 96f, "surface", joinNodes, joinSegs);
                        if (err != null) notes.Add("joining dock end " + d + ": " + err);
                    }
            }
            foreach (ushort d in docks) nm.UpdateNode(d);
            b.Append(",\"docks\":[");
            for (int k = 0; k < docks.Count; k++) b.Append(k > 0 ? "," : "").Append(docks[k]);
            b.Append("],\"newNodes\":[");
            for (int k = 0; k < joinNodes.Count; k++) b.Append(k > 0 ? "," : "").Append(joinNodes[k]);
            b.Append("],\"newSegments\":[");
            for (int k = 0; k < joinSegs.Count; k++) b.Append(k > 0 ? "," : "").Append(joinSegs[k]);
            b.Append("]");
            if (docks.Count == 0 && (info.m_buildingAI is HarborAI || info.m_buildingAI is CargoHarborAI))
                notes.Add("found no open dock end among the building's nodes");
            AppendHbNotes(b, notes);
            return b.Append("}").ToString();
        }

        static void AppendHbNotes(StringBuilder b, List<string> notes)
        {
            b.Append(",\"notes\":[");
            for (int k = 0; k < notes.Count; k++) b.Append(k > 0 ? "," : "").Append(Q(notes[k]));
            b.Append("]");
        }

        static void HbNearestRoad(Vector3 p, out float dist, out string name)
        {
            dist = float.MaxValue; name = null;
            NetManager nm = NetManager.instance;
            NetSegment[] sb = nm.m_segments.m_buffer;
            NetNode[] nb = nm.m_nodes.m_buffer;
            for (int i = 1; i < sb.Length; i++)
            {
                if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo info = sb[i].Info;
                if (info == null || info.m_class == null || info.m_class.m_service != ItemClass.Service.Road) continue;
                Vector3 a = nb[sb[i].m_startNode].m_position, d = nb[sb[i].m_endNode].m_position;
                if (Mathf.Abs(a.x - p.x) > 600 || Mathf.Abs(a.z - p.z) > 600) continue;
                Vector3 pb, pc;
                NetSegment.CalculateMiddlePoints(a, sb[i].m_startDirection, d, sb[i].m_endDirection, true, true, out pb, out pc);
                Bezier3 bz = new Bezier3(a, pb, pc, d);
                for (int k = 0; k <= 16; k++)
                {
                    Vector3 q = bz.Position(k / 16f) - p; q.y = 0;
                    float m = q.magnitude - info.m_halfWidth;
                    if (m < dist) { dist = Mathf.Max(0f, m); name = info.name; }
                }
            }
        }

        static ushort HbNearestNode(NetInfo info, Vector3 p, float max, ushort not)
        {
            NetNode[] nb = NetManager.instance.m_nodes.m_buffer;
            ushort best = 0; float bd = max * max;
            for (int i = 1; i < nb.Length; i++)
            {
                if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || nb[i].Info != info || i == not) continue;
                Vector3 d = nb[i].m_position - p; d.y = 0;
                if (d.sqrMagnitude < bd) { bd = d.sqrMagnitude; best = (ushort)i; }
            }
            if (best != 0) return best;
            // none of this net: a node right there of another net of the same kind, so an aeroplane
            // path joins the runway's own end node rather than ending on top of it (27 December 2026)
            bd = Mathf.Min(1f, max * max);
            for (int i = 1; i < nb.Length; i++)
            {
                if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || nb[i].Info == null || i == not) continue;
                if (nb[i].Info.m_class.m_service != info.m_class.m_service || nb[i].Info.m_class.m_subService != info.m_class.m_subService) continue;
                Vector3 d = nb[i].m_position - p; d.y = 0;
                if (d.sqrMagnitude < bd) { bd = d.sqrMagnitude; best = (ushort)i; }
            }
            return best;
        }

        static float HbHeight(float x, float z, string height)
        {
            if (height == "ground") return Ground(x, z);
            return TerrainManager.instance.SampleRawHeightSmoothWithWater(new Vector3(x, 0, z), false, 0f);
        }

        // lay info straight from node a to node b, splitting at step; new ids are added to the lists
        static string HbLay(NetInfo info, ushort a, ushort b, float step, string height, List<ushort> nodes, List<ushort> segs)
        {
            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            Vector3 A = nb[a].m_position, B = nb[b].m_position;
            Vector3 dir = B - A; dir.y = 0;
            float len = dir.magnitude;
            if (len < 0.5f) return "the ends are on top of each other";
            dir /= len;
            int parts = Mathf.Max(1, Mathf.CeilToInt(len / step));
            ushort prev = a;
            for (int k = 1; k <= parts; k++)
            {
                ushort next = b;
                if (k < parts)
                {
                    Vector3 p = Vector3.Lerp(A, B, (float)k / parts);
                    p.y = HbHeight(p.x, p.z, height);
                    if (!nm.CreateNode(out next, ref sm.m_randomizer, info, p, sm.m_currentBuildIndex)) return "node not created";
                    sm.m_currentBuildIndex++;
                    nodes.Add(next);
                }
                ushort seg;
                if (!nm.CreateSegment(out seg, ref sm.m_randomizer, info, prev, next, dir, -dir, sm.m_currentBuildIndex, sm.m_currentBuildIndex, false))
                    return "segment not created";
                sm.m_currentBuildIndex++;
                segs.Add(seg);
                prev = next;
            }
            return null;
        }

        // ---------------------------------------------------------------- harbourpath

        public static void Cmd_harbourpath(string[] args, string[] lines, string outPath)
        {
            string net = null, outside = "none", height = "surface";
            float step = 96f, snap = 4f;
            bool dry = false, force = false;
            List<Vector3> pts = new List<Vector3>();
            try
            {
                // the net's name may have spaces: every word before the first option
                List<string> name = new List<string>();
                foreach (string a in args)
                {
                    if (a == "dry") dry = true;
                    else if (a == "force") force = true;
                    else if (a.StartsWith("outside=")) outside = a.Substring(8);
                    else if (a.StartsWith("height=")) height = a.Substring(7);
                    else if (a.StartsWith("step=")) step = Mathf.Max(8f, P(a.Substring(5)));
                    else if (a.StartsWith("snap=")) snap = P(a.Substring(5));
                    else if (a.IndexOf('=') >= 0) throw new ArgumentException("unknown option " + a);
                    else name.Add(a);
                }
                net = string.Join(" ", name.ToArray());
                for (int i = 1; i < lines.Length; i++)
                {
                    string[] w = lines[i].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    if (w.Length < 2) continue;
                    pts.Add(new Vector3(P(w[0]), 0, P(w[1])));
                }
                if (net.Length == 0 || pts.Count < 2) throw new ArgumentException("harbourpath NET [outside=..] [height=..] [step=M] [snap=M] [dry] [force], then two or more lines of x z");
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try { HbPathRun(net, pts, outside, height, step, snap, dry, force, outPath); }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static Vector3 HbToEdge(Vector3 p, float hw)
        {
            // past the nearest edge by 0.8 half widths, the other coordinate kept off the corner
            float lim = HbEdge - hw;
            if (Mathf.Abs(p.x) >= Mathf.Abs(p.z))
            { p.x = Mathf.Sign(p.x) * (HbEdge + 0.8f * hw); p.z = Mathf.Clamp(p.z, -lim, lim); }
            else { p.z = Mathf.Sign(p.z) * (HbEdge + 0.8f * hw); p.x = Mathf.Clamp(p.x, -lim, lim); }
            return p;
        }

        static void HbPathRun(string net, List<Vector3> pts, string outside, string height, float step, float snap, bool dry, bool force, string outPath)
        {
            NetInfo info = PrefabCollection<NetInfo>.FindLoaded(net);
            if (info == null) { Answer(outPath, Fail("no network piece " + net)); return; }
            bool outStart = outside == "start" || outside == "both", outEnd = outside == "end" || outside == "both";
            if (outStart) pts[0] = HbToEdge(pts[0], info.m_halfWidth);
            if (outEnd) pts[pts.Count - 1] = HbToEdge(pts[pts.Count - 1], info.m_halfWidth);

            // split long legs; keep each point's own index for the outside ends
            List<Vector3> P2 = new List<Vector3>();
            P2.Add(pts[0]);
            for (int i = 1; i < pts.Count; i++)
            {
                Vector3 a = pts[i - 1], c = pts[i];
                float len = new Vector2(c.x - a.x, c.z - a.z).magnitude;
                int parts = Mathf.Max(1, Mathf.CeilToInt(len / step));
                for (int k = 1; k <= parts; k++) P2.Add(Vector3.Lerp(a, c, (float)k / parts));
            }
            for (int i = 0; i < P2.Count; i++) { Vector3 p = P2[i]; p.y = HbHeight(Mathf.Clamp(p.x, -8600f, 8600f), Mathf.Clamp(p.z, -8600f, 8600f), height); P2[i] = p; }

            // the water check the path tool makes (ShipPathAI.CheckBuildPosition)
            float radius = info.m_halfWidth;
            ShipPathAI ship = info.m_netAI as ShipPathAI;
            if (ship != null && ship.m_transportInfo != null && ship.m_transportInfo.m_vehicleType == VehicleInfo.VehicleType.Ship
                && ship.m_transportInfo.m_transportType.ToString() != "Fishing") radius = 100f;
            List<int> dryLegs = new List<int>();
            if (ship != null)
                for (int i = 1; i < P2.Count; i++)
                {
                    Vector2 a = new Vector2(Mathf.Clamp(P2[i - 1].x, -8600f, 8600f), Mathf.Clamp(P2[i - 1].z, -8600f, 8600f));
                    Vector2 c = new Vector2(Mathf.Clamp(P2[i].x, -8600f, 8600f), Mathf.Clamp(P2[i].z, -8600f, 8600f));
                    if (!TerrainManager.instance.HasWater(new Segment2(a, c), radius, false)) dryLegs.Add(i - 1);
                }

            ushort snapA = snap > 0 ? HbNearestNode(info, P2[0], snap, 0) : (ushort)0;
            ushort snapB = snap > 0 ? HbNearestNode(info, P2[P2.Count - 1], snap, 0) : (ushort)0;
            StringBuilder b = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false") + ",\"net\":" + Q(info.name)
                + ",\"points\":" + P2.Count + ",\"waterRadius\":" + F(radius) + ",\"snapStart\":" + snapA + ",\"snapEnd\":" + snapB
                + ",\"start\":" + V(P2[0]) + ",\"end\":" + V(P2[P2.Count - 1]) + ",\"dryLegs\":[");
            for (int k = 0; k < dryLegs.Count; k++) b.Append(k > 0 ? "," : "").Append(dryLegs[k]);
            b.Append("]");
            if (dry) { Answer(outPath, b.Append("}").ToString()); return; }
            // the path tool refuses a ship path with land this close; so does this, unless told to lay it anyway
            if (dryLegs.Count > 0 && !force)
            {
                Answer(outPath, b.Append(",\"error\":").Append(Q("land within " + F(radius) + " m of " + dryLegs.Count
                    + " legs, which the path tool would refuse; nothing laid (add force to lay it anyway)")).Append("}").ToString());
                return;
            }

            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            NetNode[] nb = nm.m_nodes.m_buffer;
            List<ushort> nodes = new List<ushort>(), segs = new List<ushort>(), ids = new List<ushort>();
            string err = null;
            for (int i = 0; i < P2.Count && err == null; i++)
            {
                ushort id = 0;
                if (i == 0 && snapA != 0 && !outStart) id = snapA;
                else if (i == P2.Count - 1 && snapB != 0 && !outEnd) id = snapB;
                else
                {
                    if (!nm.CreateNode(out id, ref sm.m_randomizer, info, P2[i], sm.m_currentBuildIndex)) { err = "node " + i + " not created"; break; }
                    sm.m_currentBuildIndex++;
                    NetNode.Flags f = nb[id].m_flags;
                    if (height == "ground") { f |= NetNode.Flags.OnGround; nb[id].m_elevation = 0; }
                    if ((i == 0 && outStart) || (i == P2.Count - 1 && outEnd)) f |= NetNode.Flags.Outside;
                    nb[id].m_flags = f;
                    nodes.Add(id);
                }
                ids.Add(id);
            }
            for (int i = 1; i < ids.Count && err == null; i++)
            {
                Vector3 tA = HbTangent(P2, i - 1), tB = HbTangent(P2, i);
                ushort seg;
                if (!nm.CreateSegment(out seg, ref sm.m_randomizer, info, ids[i - 1], ids[i], tA, -tB, sm.m_currentBuildIndex, sm.m_currentBuildIndex, false))
                { err = "segment " + i + " not created"; break; }
                sm.m_currentBuildIndex++;
                segs.Add(seg);
            }
            foreach (ushort id in ids) nm.UpdateNode(id);
            foreach (ushort s in segs) nm.UpdateSegment(s);
            // the outside connection building comes when the game next works out the node; update
            // the outer nodes again a little later so the Incoming and Outgoing flags are set
            List<ushort> outer = new List<ushort>();
            if (outStart && ids.Count > 0) outer.Add(ids[0]);
            if (outEnd && ids.Count > 0) outer.Add(ids[ids.Count - 1]);
            if (outer.Count > 0)
            {
                Job job = new Job();
                job.Frames = 30;
                job.Step = delegate
                {
                    SimulationManager.instance.AddAction(delegate { foreach (ushort o in outer) NetManager.instance.UpdateNode(o); });
                    return true;
                };
                jobs.Add(job);
            }
            b.Append(",\"newNodes\":[");
            for (int k = 0; k < nodes.Count; k++) b.Append(k > 0 ? "," : "").Append(nodes[k]);
            b.Append("],\"newSegments\":[");
            for (int k = 0; k < segs.Count; k++) b.Append(k > 0 ? "," : "").Append(segs[k]);
            b.Append("],\"outer\":[");
            for (int k = 0; k < outer.Count; k++) b.Append(k > 0 ? "," : "").Append(outer[k]);
            b.Append("]");
            if (err != null) b.Append(",\"error\":").Append(Q(err));
            Answer(outPath, b.Append("}").ToString());
        }

        // the flat direction of the line at point i, from its neighbours
        static Vector3 HbTangent(List<Vector3> P2, int i)
        {
            Vector3 a = P2[Mathf.Max(0, i - 1)], c = P2[Mathf.Min(P2.Count - 1, i + 1)];
            Vector3 d = c - a; d.y = 0;
            return d.sqrMagnitude > 0 ? d.normalized : Vector3.forward;
        }

        // ---------------------------------------------------------------- harbourremove

        static List<ushort> HbIds(string s)
        {
            List<ushort> ids = new List<ushort>();
            foreach (string w in s.Split(','))
                if (w.Trim().Length > 0) ids.Add(ushort.Parse(w.Trim(), CultureInfo.InvariantCulture));
            return ids;
        }

        public static void Cmd_harbourremove(string[] args, string[] lines, string outPath)
        {
            List<ushort> bs = new List<ushort>(), ss = new List<ushort>(), ns = new List<ushort>();
            try
            {
                foreach (string a in args)
                {
                    if (a.StartsWith("b=")) bs.AddRange(HbIds(a.Substring(2)));
                    else if (a.StartsWith("s=")) ss.AddRange(HbIds(a.Substring(2)));
                    else if (a.StartsWith("n=")) ns.AddRange(HbIds(a.Substring(2)));
                    else throw new ArgumentException("harbourremove [b=ID,ID] [s=ID,ID] [n=ID,ID]");
                }
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    BuildingManager bm = BuildingManager.instance;
                    NetManager nm = NetManager.instance;
                    Building[] bb = bm.m_buildings.m_buffer;
                    int nb = 0, nsg = 0, nn = 0;
                    foreach (ushort id in bs)
                    {
                        if ((bb[id].m_flags & Building.Flags.Created) == 0) continue;
                        List<ushort> chain = new List<ushort>();
                        for (ushort s = bb[id].m_subBuilding; s != 0 && chain.Count < 64; s = bb[s].m_subBuilding) chain.Add(s);
                        for (int k = chain.Count - 1; k >= 0; k--)
                            if ((bb[chain[k]].m_flags & Building.Flags.Created) != 0) bm.ReleaseBuilding(chain[k]);
                        bm.ReleaseBuilding(id);
                        nb++;
                    }
                    foreach (ushort s in ss)
                        if ((nm.m_segments.m_buffer[s].m_flags & NetSegment.Flags.Created) != 0) { nm.ReleaseSegment(s, false); nsg++; }
                    foreach (ushort n in ns)
                        if ((nm.m_nodes.m_buffer[n].m_flags & NetNode.Flags.Created) != 0 && nm.m_nodes.m_buffer[n].CountSegments() == 0)
                        { nm.ReleaseNode(n); nn++; }
                    Answer(outPath, "{\"ok\":true,\"buildings\":" + nb + ",\"segments\":" + nsg + ",\"nodes\":" + nn + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // ---------------------------------------------------------------- harbourlist

        public static void Cmd_harbourlist(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    BuildingManager bm = BuildingManager.instance;
                    NetManager nm = NetManager.instance;
                    Building[] bb = bm.m_buildings.m_buffer;
                    NetNode[] nb = nm.m_nodes.m_buffer;
                    NetSegment[] sb = nm.m_segments.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                    bool first = true;
                    for (int i = 1; i < bb.Length; i++)
                    {
                        if ((bb[i].m_flags & Building.Flags.Created) == 0 || bb[i].m_parentBuilding != 0) continue;
                        BuildingInfo info = bb[i].Info;
                        if (info == null || !HbBuilding(info)) continue;
                        b.Append(first ? "" : ",").Append("{\"id\":").Append(i).Append(",\"name\":").Append(Q(info.name))
                         .Append(",\"pos\":").Append(V(bb[i].m_position)).Append(",\"angle\":").Append(F(bb[i].m_angle))
                         .Append(",\"flags\":").Append(Q(bb[i].m_flags.ToString())).Append(",\"ends\":[");
                        first = false;
                        bool f2 = true;
                        int chain = 0;
                        for (ushort part = (ushort)i; part != 0 && chain < 64; part = bb[part].m_subBuilding, chain++)
                        {
                            int guard = 0;
                            for (ushort n = bb[part].m_netNode; n != 0 && guard < 32768; n = nb[n].m_nextBuildingNode, guard++)
                            {
                                NetInfo ni = nb[n].Info;
                                if (ni == null || !(ni.m_netAI is ShipDockAI || ni.m_netAI is RunwayAI)) continue;
                                // A ship dock or a runway end links by lane (ShipDockAI and RunwayAI.UpdateLaneConnection,
                                // ships only for docks). A ferry dock has no lane link: a Ferry Path piece joins its end node.
                                ShipDockAI dock = ni.m_netAI as ShipDockAI;
                                bool ferry = dock != null && dock.m_transportInfo != null && dock.m_transportInfo.m_vehicleType != VehicleInfo.VehicleType.Ship;
                                int segs = nb[n].CountSegments();
                                bool linked;
                                if (!ferry)
                                {
                                    if (segs != 1) continue;
                                    linked = nb[n].m_lane != 0;
                                }
                                else
                                {
                                    bool path = false;
                                    for (int k = 0; k < 8; k++)
                                    {
                                        ushort sg = nb[n].GetSegment(k);
                                        if (sg != 0 && sb[sg].Info != null && !(sb[sg].Info.m_netAI is ShipDockAI)) path = true;
                                    }
                                    if (segs != 1 && !path) continue;      // a node inside the dock
                                    linked = path;
                                }
                                b.Append(f2 ? "" : ",").Append("{\"node\":").Append(n).Append(",\"net\":").Append(Q(ni.name))
                                 .Append(",\"pos\":").Append(V(nb[n].m_position)).Append(",\"linked\":").Append(linked ? "true" : "false")
                                 .Append(",\"by\":").Append(Q(ferry ? "segment" : "lane"))
                                 .Append(",\"segments\":").Append(segs).Append("}");
                                f2 = false;
                            }
                        }
                        b.Append("]}");
                    }
                    b.Append("],\"paths\":{");
                    Dictionary<string, int> count = new Dictionary<string, int>();
                    Dictionary<string, int> outs = new Dictionary<string, int>();
                    for (int i = 1; i < sb.Length; i++)
                    {
                        if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                        NetInfo ni = sb[i].Info;
                        if (ni == null || !HbPathNet(ni) || ni.m_netAI is ShipDockAI) continue;
                        if ((sb[i].m_flags & NetSegment.Flags.Untouchable) != 0) continue;   // a building's own
                        count[ni.name] = (count.ContainsKey(ni.name) ? count[ni.name] : 0) + 1;
                    }
                    for (int i = 1; i < nb.Length; i++)
                    {
                        if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || (nb[i].m_flags & NetNode.Flags.Outside) == 0) continue;
                        NetInfo ni = nb[i].Info;
                        if (ni == null || !HbPathNet(ni)) continue;
                        outs[ni.name] = (outs.ContainsKey(ni.name) ? outs[ni.name] : 0) + 1;
                    }
                    first = true;
                    foreach (KeyValuePair<string, int> kv in count)
                    {
                        b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":{\"segments\":").Append(kv.Value)
                         .Append(",\"outside\":").Append(outs.ContainsKey(kv.Key) ? outs[kv.Key] : 0).Append("}");
                        first = false;
                    }
                    Answer(outPath, b.Append("}}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
