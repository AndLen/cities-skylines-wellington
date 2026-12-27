// Concrete median: gives SH1 and SH2's two-way UK motorway pieces a single concrete barrier
// down the middle, like Wellington's, in place of the pack's grass median and guard rails.
//
//   median status          whether the map in memory carries the median marker, its settings,
//                          which pieces are changed now and what was done to each, and what the
//                          bridge did when the map loaded
//   median on [k=v ...]    write the marker into the map (it goes into the file at the next save,
//                          and a city started from the map inherits it) and change the pieces now;
//                          settings given are kept in the marker ("on reset" starts from the
//                          defaults)
//   median off             take the marker out and put the pieces back as the pack made them
//   median apply [k=v ...] change the pieces now without touching the marker, to try settings
//   median restore         put the pieces back without touching the marker
//   median dump [text]     what the pieces are made of: every segment and node entry (mesh,
//                          vertex ranges, material, flags) and every lane with its props; text
//                          picks pieces by name, otherwise the UK two-way pieces and the donor
//   median defaults        the default settings
//
// What it changes, and why it is safe for players without our mod:
//  - Nothing saved in the map changes except one entry in SimulationManager's
//    m_serializableDataStorage ("WellingtonBridge.ConcreteMedian"). The map keeps naming the UK
//    pack's pieces (PrefabCollection saves names, and BindPrefabs matches them by name), so a
//    player without our mod loads the same roads with the pack's own grass median. A game
//    without the mod keeps the entry as unknown bytes and writes it back unchanged when it saves
//    (SimulationManager.Data, the same behaviour Bridge_PaintSave.cs relies on).
//  - The change exists only in memory: the NetInfo of each UK two-way piece gets new m_segments
//    and m_nodes arrays and new NetLaneProps on its lanes. The originals are kept, so "off" and the
//    bridge's OnLevelUnloading put them back exactly. NetInfo objects survive the next load when
//    the environment stays the same (LoadingManager.LoadLevelCoroutine only calls
//    DestroyAllPrefabs on an environment or theme change), so the change is always undone first.
//  - The originals are kept in AppDomain data, not in a static field, because this library is
//    loaded again each time it is rebuilt, and the bridge may load its own copy at load time.
//
// How the barrier is drawn (from the decompiled NetSegment.RenderSegments and NetInfo.InitSegmentInfo):
//  - RenderSegments draws every entry of info.m_segments whose flags pass CheckFlags (all flags
//    zero always pass) with Graphics.DrawMesh(m_segmentMesh, ..., m_segmentMaterial, m_layer).
//    The net shader bends the mesh along the segment: mesh x is metres across the piece (0 in
//    the middle, +-m_halfWidth at the edges; _MeshScale.x is 0.5/m_halfWidth), mesh z is metres
//    along a nominal segment of m_segmentLength (_MeshScale.y is 1/m_segmentLength), and mesh y
//    is height above the curve. So the barrier is a mesh in metres, x within +-0.4, z from
//    -L/2 to L/2 in 16 steps so it bends with the road, y from the carriageway up 0.81 m.
//  - Bend nodes draw the same m_segments (NetNode.RenderSegments), so the barrier carries on
//    through bends. Junction and end nodes draw m_nodes, so it stops at a Y with an end cap.
//  - With no m_lodMesh, NetInfo.RefreshLevelOfDetail keeps m_lodRenderDistance at 100000, so the
//    barrier always draws in full; NetInfo.InitMeshData leaves m_combinedLod null, and the far
//    group meshes (NetSegment.PopulateGroupData) skip entries without one, so beyond the group
//    distance the barrier is not drawn at all.
//  - The material is a copy of a base-game net material: segment entry of "Highway Elevated"
//    with the most parapet vertices, so it bends with the same shader, made the way
//    InitSegmentInfo makes m_segmentMaterial (NET_SEGMENT keyword, colour alpha 0). Its texture
//    coordinates are the box of that mesh's parapet vertices (|x| > halfWidth - 0.6, y > 0.4), so
//    the barrier shows the parapet's concrete. shots/netinfo.json gives Highway Elevated
//    halfWidth 11 and m_requireSurfaceMaps false, so the material needs no surface maps.
//
// How the grass and rails go, whatever the asset is made of (the pack's meshes are not in the
// decompile; median dump shows them):
//  - lane props whose place across the piece falls in the median (lane m_position plus the
//    prop's m_position.x, mirrored for backward lanes as NetLane.RefreshInstance mirrors it)
//    are left out of a copy of the lane's NetLaneProps, except lights unless props=all;
//  - a segment or node entry whose mesh lies wholly in the median is left out;
//  - in a road mesh with raised parts in the median (kerbs, grass, rails above the carriageway
//    by more than "raise"), a copy of the mesh leaves out every upward part of the median and
//    fills it with a flat strip a centimetre under the carriageway (filldrop), textured at one
//    point of the mesh's own asphalt: the middle of the inner lane, which carries no line.
//  The median is the space between the inner vehicle lanes' edges: |lane m_position| minus
//  half its m_width. The trial dump (shots/trial/dump.json, segment 143) puts 4L2W-24's lanes at
//  +-3.75 and +-6.75 m, 3 m apart, so its median is about 4.5 m. narrow=S moves every lane S
//  metres towards the middle and squeezes the mesh to match (the median by S each side, the
//  lanes moved whole, the outer shoulder taking up the rest), and asks the simulation to redo
//  the lanes (NetSegment.UpdateLanes on the simulation thread, as RoadBaseAI does). narrow=0.75
//  makes a 3 m median. Lanes keep their direction, so traffic keeps left.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using System.Threading;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const string MdDataId = "WellingtonBridge.ConcreteMedian";   // read by mod/Bridge_Median.cs too
        const string MdTag = "WellingtonMedian";                     // in the name of every mesh made here
        const string MdStateKey = "WellingtonBridge.MedianState";    // AppDomain data: NetInfo -> originals
        const string MdLoadKey = "WellingtonBridge.MedianLastLoad";  // AppDomain data: the last load's report
        const string MdDonorName = "Highway Elevated";
        // the pack's two-way motorways (scripts/ukmotorway.py TWO_WAY, read from the pack's asset files
        // on 6 December 2026), the lit and unlit four-lane one, and their versions; " T" is left
        // alone so tunnels keep their own look
        static readonly string[] MdFamilies = {
            "1718180429.UKR-MW 4L2W-24 L", "1718180429.UKR-MW 4L2W-24 NL",
            "1718180429.UKR-MW 6L2W-30", "1718180429.UKR-MW 8L2W-36" };
        static readonly string[] MdVersions = { "_Data", " E", " B", " S" };
        const int MdRings = 17;   // rings of vertices along a segment, 16 steps of 4 m on a 64 m segment

        // ---- settings, kept in the marker ----

        class MdSettings
        {
            public bool barrier = true;       // add the barrier
            public float width = 0.8f;        // barrier base width (m)
            public float height = 0.81f;      // barrier height (m): an F-shape concrete barrier is 810 mm
            public int sides = 2;             // 2 draws each face both ways, so it shows even if the shader mirrors it
            public string uv = "parapet";     // parapet: the donor's parapet box; flat: its middle point; box: uvbox
            public float u0, v0, u1, v1;      // uvbox when uv=box
            public string props = "keeplights"; // which median props go: keeplights, all or none
            public bool entries = true;       // leave out entries wholly in the median
            public bool strip = true;         // cut raised median parts out of road meshes
            public bool fill = true;          // and fill the gap with asphalt
            public float tol = 0.15f;         // how far past the lane edge a median part may reach (m)
            public float raise = 0.04f;       // height over the carriageway that counts as raised (m)
            public float fillhalf = 0f;       // >0: cut and fill everything up to this far from the middle
            public float filldrop = 0.01f;    // the fill sits this far under the carriageway (m)
            public float narrow = 0f;         // move the lanes this far towards the middle (m)

            public string Set(string kv)
            {
                int eq = kv.IndexOf('=');
                if (eq <= 0) return "not key=value: " + kv;
                string k = kv.Substring(0, eq).Trim().ToLowerInvariant(), v = kv.Substring(eq + 1).Trim();
                try
                {
                    switch (k)
                    {
                        case "barrier": barrier = B(v); break;
                        case "width": width = Mathf.Clamp(P(v), 0.2f, 2f); break;
                        case "height": height = Mathf.Clamp(P(v), 0.2f, 2f); break;
                        case "sides": sides = v == "1" ? 1 : 2; break;
                        case "uv":
                            if (v != "parapet" && v != "flat" && v != "box") return "uv is parapet, flat or box";
                            uv = v; break;
                        case "uvbox":
                            string[] p = v.Split(',');
                            if (p.Length != 4) return "uvbox is u0,v0,u1,v1";
                            u0 = P(p[0]); v0 = P(p[1]); u1 = P(p[2]); v1 = P(p[3]); uv = "box"; break;
                        case "props":
                            if (v != "keeplights" && v != "all" && v != "none") return "props is keeplights, all or none";
                            props = v; break;
                        case "entries": entries = B(v); break;
                        case "strip": strip = B(v); break;
                        case "fill": fill = B(v); break;
                        case "tol": tol = Mathf.Clamp(P(v), 0f, 2f); break;
                        case "raise": raise = Mathf.Clamp(P(v), 0.005f, 2f); break;
                        case "fillhalf": fillhalf = Mathf.Clamp(P(v), 0f, 6f); break;
                        case "filldrop": filldrop = Mathf.Clamp(P(v), 0f, 0.2f); break;
                        case "narrow": narrow = Mathf.Clamp(P(v), 0f, 3f); break;
                        default: return "unknown setting " + k;
                    }
                }
                catch (FormatException) { return "bad number in " + kv; }
                return null;
            }

            static bool B(string v) { return v == "1" || v == "on" || v == "true" || v == "yes"; }

            public override string ToString()
            {
                return "barrier=" + (barrier ? 1 : 0) + " width=" + F(width) + " height=" + F(height) + " sides=" + sides +
                       " uv=" + uv + (uv == "box" ? " uvbox=" + F(u0) + "," + F(v0) + "," + F(u1) + "," + F(v1) : "") +
                       " props=" + props + " entries=" + (entries ? 1 : 0) + " strip=" + (strip ? 1 : 0) + " fill=" + (fill ? 1 : 0) +
                       " tol=" + F(tol) + " raise=" + F(raise) + " fillhalf=" + F(fillhalf) + " filldrop=" + F(filldrop) +
                       " narrow=" + F(narrow);
            }
        }

        // the marker: "WBCM", a format byte (1), then the settings as UTF-8 "key=value key=value"
        static byte[] MdMarkerBytes(MdSettings st)
        {
            byte[] s = Encoding.UTF8.GetBytes(st.ToString());
            byte[] d = new byte[5 + s.Length];
            d[0] = (byte)'W'; d[1] = (byte)'B'; d[2] = (byte)'C'; d[3] = (byte)'M'; d[4] = 1;
            Buffer.BlockCopy(s, 0, d, 5, s.Length);
            return d;
        }

        // settings from marker bytes; problem says what was wrong (the defaults are used for it)
        static MdSettings MdParseMarker(byte[] d, out string problem)
        {
            MdSettings st = new MdSettings();
            problem = null;
            if (d.Length < 5 || d[0] != 'W' || d[1] != 'B' || d[2] != 'C' || d[3] != 'M') { problem = "not a median marker"; return st; }
            if (d[4] != 1) { problem = "marker format " + d[4] + ", this reads format 1"; return st; }
            foreach (string kv in Encoding.UTF8.GetString(d, 5, d.Length - 5).Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries))
            {
                string e = st.Set(kv);
                if (e != null) problem = (problem == null ? "" : problem + "; ") + e;
            }
            return st;
        }

        static byte[] MdReadMarker() { return MdReadData(MdDataId); }

        static void MdWriteMarker(byte[] d) { MdWriteData(MdDataId, d); }

        // an entry of SimulationManager's m_serializableDataStorage (saved with the map), or null
        static byte[] MdReadData(string id)
        {
            SimulationManager sm = SimulationManager.instance;
            byte[] d = null;
            while (!Monitor.TryEnter(sm.m_serializableDataStorage, SimulationManager.SYNCHRONIZE_TIMEOUT)) { }
            try { sm.m_serializableDataStorage.TryGetValue(id, out d); }
            finally { Monitor.Exit(sm.m_serializableDataStorage); }
            return d;
        }

        // writes the entry, or takes it out when d is null
        static void MdWriteData(string id, byte[] d)
        {
            SimulationManager sm = SimulationManager.instance;
            while (!Monitor.TryEnter(sm.m_serializableDataStorage, SimulationManager.SYNCHRONIZE_TIMEOUT)) { }
            try
            {
                if (d == null) sm.m_serializableDataStorage.Remove(id);
                else sm.m_serializableDataStorage[id] = d;
            }
            finally { Monitor.Exit(sm.m_serializableDataStorage); }
        }

        // only modes that read a map or city file (the list in Bridge_PaintSave.cs Applies): "new
        // map" and the asset editor keep whatever the storage held before
        static bool MdFileMode()
        {
            SimulationMetaData meta = SimulationManager.instance.m_metaData;
            if (meta == null) return false;
            switch (meta.m_updateMode)
            {
                case SimulationManager.UpdateMode.LoadMap:
                case SimulationManager.UpdateMode.NewGameFromMap:
                case SimulationManager.UpdateMode.LoadGame:
                case SimulationManager.UpdateMode.NewScenarioFromGame:
                case SimulationManager.UpdateMode.NewScenarioFromMap:
                case SimulationManager.UpdateMode.LoadScenario:
                case SimulationManager.UpdateMode.NewGameFromScenario:
                case SimulationManager.UpdateMode.UpdateScenarioFromGame:
                case SimulationManager.UpdateMode.UpdateScenarioFromMap:
                    return true;
                default:
                    return false;
            }
        }

        // ---- the originals, shared by every copy of this library ----

        // NetInfo -> object[] { Segment[] segments, Node[] nodes, NetLaneProps[] laneProps,
        // float[] lanePositions, int netLayers, List<UnityEngine.Object> made, string report }
        static Hashtable MdState()
        {
            Hashtable h = AppDomain.CurrentDomain.GetData(MdStateKey) as Hashtable;
            if (h == null) { h = new Hashtable(); AppDomain.CurrentDomain.SetData(MdStateKey, h); }
            return h;
        }

        // ---- the bridge's calls (mod/Bridge_Median.cs), on the main thread ----

        // When a map or city has loaded: change the pieces if the map carries the marker, otherwise
        // make sure they are as the pack made them. Returns JSON.
        public static string MedianForLoad()
        {
            StringBuilder b = new StringBuilder("{\"time\":").Append(Q(DateTime.Now.ToString("s")));
            try
            {
                SimulationMetaData meta = SimulationManager.instance.m_metaData;
                b.Append(",\"mode\":").Append(Q(meta == null ? "unknown" : meta.m_updateMode.ToString()));
                bool moved;
                int restored = MdRestore(out moved);
                b.Append(",\"restoredFirst\":").Append(restored);
                byte[] marker = MdFileMode() ? MdReadMarker() : null;
                if (!MdFileMode()) b.Append(",\"applied\":false,\"reason\":\"this mode loads no map or city file\"");
                else if (marker == null) b.Append(",\"applied\":false,\"reason\":\"the map carries no median marker\"");
                else
                {
                    string problem;
                    MdSettings st = MdParseMarker(marker, out problem);
                    if (problem != null) b.Append(",\"markerProblem\":").Append(Q(problem));
                    b.Append(",\"settings\":").Append(Q(st.ToString()));
                    StringBuilder rep = new StringBuilder();
                    int n = MdApply(st, rep);
                    b.Append(",\"applied\":").Append(n > 0 ? "true" : "false").Append(",\"pieces\":").Append(n).Append(",\"report\":[").Append(rep).Append("]");
                }
            }
            catch (Exception e) { b.Append(",\"error\":").Append(Q(e.ToString())); }
            // the drawn median paths of the default build (mod/Handlers_Medians.cs) load here too,
            // so a bridge built before they existed still draws them
            try { b.Append(",\"medianPaths\":").Append(MediansForLoad()); }
            catch (Exception e) { b.Append(",\"medianPathsError\":").Append(Q(e.ToString())); }
            try { b.Append(",\"edgeFog\":").Append(EdgeFogForLoad()); }
            catch (Exception e) { b.Append(",\"edgeFogError\":").Append(Q(e.ToString())); }
            string json = b.Append("}").ToString();
            AppDomain.CurrentDomain.SetData(MdLoadKey, json);
            Debug.Log("[WellingtonBridge] median load: " + json);
            return json;
        }

        // When the level unloads: put the pieces back, so the next load starts from the pack's own.
        public static string MedianForUnload()
        {
            bool moved;
            int n = MdRestore(out moved);
            string paths;
            try { paths = MediansForUnload(); }
            catch (Exception e) { paths = Q(e.ToString()); }
            return "{\"restored\":" + n + ",\"medianPaths\":" + paths + "}";
        }

        // ---- the command ----

        public static void Cmd_median(string[] args, string[] lines, string outPath)
        {
            try
            {
                string sub = args.Length > 0 ? args[0] : "status";
                StringBuilder b = new StringBuilder("{\"ok\":true,\"command\":").Append(Q(sub));
                switch (sub)
                {
                    case "on":
                    case "apply":
                    {
                        MdSettings st = new MdSettings();
                        byte[] old = MdReadMarker();
                        bool reset = false;
                        for (int i = 1; i < args.Length; i++) if (args[i] == "reset") reset = true;
                        if (old != null && !reset)
                        {
                            string problem;
                            st = MdParseMarker(old, out problem);
                            if (problem != null) b.Append(",\"markerProblem\":").Append(Q(problem));
                        }
                        for (int i = 1; i < args.Length; i++)
                        {
                            if (args[i] == "reset") continue;
                            string e = st.Set(args[i]);
                            if (e != null) { Answer(outPath, Fail(e)); return; }
                        }
                        if (sub == "on") MdWriteMarker(MdMarkerBytes(st));
                        StringBuilder rep = new StringBuilder();
                        int n = MdApply(st, rep);
                        b.Append(",\"marker\":").Append(MdReadMarker() != null ? "true" : "false")
                         .Append(",\"settings\":").Append(Q(st.ToString()))
                         .Append(",\"pieces\":").Append(n).Append(",\"report\":[").Append(rep).Append("]");
                        if (n == 0) b.Append(",\"note\":").Append(Q("no UK two-way motorway piece is loaded; is the UK Road Project Motorways Pack (1718180429) subscribed?"));
                        break;
                    }
                    case "off":
                    case "restore":
                    {
                        if (sub == "off") MdWriteMarker(null);
                        bool moved;
                        int n = MdRestore(out moved);
                        b.Append(",\"marker\":").Append(MdReadMarker() != null ? "true" : "false")
                         .Append(",\"restored\":").Append(n).Append(",\"lanesMovedBack\":").Append(moved ? "true" : "false");
                        break;
                    }
                    case "status":
                    {
                        byte[] m = MdReadMarker();
                        b.Append(",\"marker\":").Append(m != null ? "true" : "false");
                        if (m != null)
                        {
                            string problem;
                            MdSettings st = MdParseMarker(m, out problem);
                            b.Append(",\"settings\":").Append(Q(st.ToString()));
                            if (problem != null) b.Append(",\"markerProblem\":").Append(Q(problem));
                        }
                        b.Append(",\"fileMode\":").Append(MdFileMode() ? "true" : "false");
                        b.Append(",\"bridgeHasLoader\":").Append(MdBridgeHasLoader() ? "true" : "false");
                        object last = AppDomain.CurrentDomain.GetData(MdLoadKey);
                        b.Append(",\"lastLoad\":").Append(last as string ?? "null");
                        b.Append(",\"changed\":[");
                        bool first = true;
                        foreach (DictionaryEntry e in MdState())
                        {
                            NetInfo info = e.Key as NetInfo;
                            object[] o = (object[])e.Value;
                            if (!first) b.Append(",");
                            first = false;
                            b.Append("{\"name\":").Append(Q(info != null ? info.name : "(destroyed)")).Append(",\"report\":").Append((string)o[6]).Append("}");
                        }
                        b.Append("]");
                        break;
                    }
                    case "dump":
                    {
                        string filter = args.Length > 1 ? string.Join(" ", args, 1, args.Length - 1) : null;
                        b.Append(",\"pieces\":[").Append(MdDump(filter)).Append("]");
                        break;
                    }
                    case "defaults":
                        b.Append(",\"settings\":").Append(Q(new MdSettings().ToString()));
                        break;
                    default:
                        Answer(outPath, Fail("median on|off|status|apply|restore|dump [text]|defaults"));
                        return;
                }
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        static bool MdBridgeHasLoader()
        {
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                try { if (a.GetType("WellingtonBridge.MedianLoad") != null) return true; }
                catch (Exception) { }
            }
            return false;
        }

        // ---- applying and restoring ----

        static List<NetInfo> MdTargets()
        {
            List<NetInfo> l = new List<NetInfo>();
            foreach (string f in MdFamilies)
                foreach (string v in MdVersions)
                {
                    NetInfo info = PrefabCollection<NetInfo>.FindLoaded(f + v);
                    if (info != null && !l.Contains(info)) l.Add(info);
                }
            return l;
        }

        // Puts every changed piece back, destroys what was made, and refreshes their segments.
        // Returns the number of pieces put back.
        static int MdRestore(out bool lanesMoved)
        {
            lanesMoved = false;
            Hashtable h = MdState();
            List<NetInfo> infos = new List<NetInfo>();
            foreach (DictionaryEntry e in h)
            {
                NetInfo info = e.Key as NetInfo;
                object[] o = (object[])e.Value;
                if (info != null)
                {
                    info.m_segments = (NetInfo.Segment[])o[0];
                    info.m_nodes = (NetInfo.Node[])o[1];
                    NetLaneProps[] props = (NetLaneProps[])o[2];
                    float[] pos = (float[])o[3];
                    if (info.m_lanes != null)
                        for (int i = 0; i < info.m_lanes.Length && i < props.Length; i++)
                        {
                            info.m_lanes[i].m_laneProps = props[i];
                            if (info.m_lanes[i].m_position != pos[i]) { info.m_lanes[i].m_position = pos[i]; lanesMoved = true; }
                        }
                    info.m_netLayers = (int)o[4];
                    infos.Add(info);
                }
                foreach (UnityEngine.Object made in (List<UnityEngine.Object>)o[5])
                    if (made != null) UnityEngine.Object.Destroy(made);
            }
            h.Clear();
            if (infos.Count > 0) MdRefresh(infos, lanesMoved);
            return infos.Count;
        }

        // Changes every loaded UK two-way piece; report gets one JSON object per piece. Returns the
        // number of pieces changed.
        static int MdApply(MdSettings st, StringBuilder report)
        {
            bool moved;
            MdRestore(out moved);
            Rect box;
            int parapet;
            string donorNote;
            NetInfo.Segment donorSeg = MdDonor(out box, out parapet, out donorNote);
            Material donorMat = donorSeg != null ? donorSeg.m_material : null;
            if (st.uv == "box") box = Rect.MinMaxRect(st.u0, st.v0, st.u1, st.v1);
            else if (parapet == 0) box = new Rect(0.5f, 0.5f, 0f, 0f);
            if (st.uv == "flat") box = new Rect(box.center.x, box.center.y, 0f, 0f);

            Hashtable h = MdState();
            List<NetInfo> done = new List<NetInfo>();
            bool lanes = false;
            bool first = true;
            foreach (NetInfo info in MdTargets())
            {
                StringBuilder r = new StringBuilder();
                bool laneMoved;
                object[] orig = MdApplyOne(info, st, donorMat, box, r, out laneMoved);
                if (!first) report.Append(",");
                first = false;
                string rj = "{\"name\":" + Q(info.name) + (donorNote != null ? ",\"donorNote\":" + Q(donorNote) : "") +
                            ",\"donorUv\":[" + F(box.xMin) + "," + F(box.yMin) + "," + F(box.xMax) + "," + F(box.yMax) + "],\"parapetVertices\":" + parapet +
                            r + "}";
                report.Append(rj);
                if (orig == null) continue;
                orig[6] = rj;
                h[info] = orig;
                done.Add(info);
                lanes |= laneMoved;
            }
            if (done.Count > 0) MdRefresh(done, lanes);
            return done.Count;
        }

        // The donor: the Highway Elevated segment entry with the most parapet vertices (the barrier
        // takes its material, and its texture coordinates from the box of those vertices). Null
        // if there is none; note says what was missing.
        static NetInfo.Segment MdDonor(out Rect box, out int parapet, out string note)
        {
            box = new Rect(0f, 0f, 0f, 0f);
            parapet = 0;
            NetInfo.Segment best = null;
            NetInfo donor = PrefabCollection<NetInfo>.FindLoaded(MdDonorName);
            if (donor == null || donor.m_segments == null) { note = "no " + MdDonorName; return null; }
            note = null;
            foreach (NetInfo.Segment ds in donor.m_segments)
            {
                if (ds.m_material == null) continue;
                Rect r;
                int c = MdParapetUv(ds.m_mesh, donor.m_halfWidth, out r);
                if (c == 0) c = MdParapetUv(ds.m_lodMesh, donor.m_halfWidth, out r);
                if (best == null || c > parapet) { best = ds; box = r; parapet = c; }
            }
            if (best == null) note = MdDonorName + " has no segment material";
            else if (parapet == 0) note = "no readable parapet vertices in " + MdDonorName + "; using the middle of its texture";
            return best;
        }

        // A segment material made from a net material the way NetInfo.InitSegmentInfo makes
        // m_segmentMaterial: a copy with the NET_SEGMENT keyword and the colour's alpha 0.
        static Material MdSegmentMaterial(Material donorMat)
        {
            Material m = new Material(donorMat);
            m.EnableKeyword("NET_SEGMENT");
            Color col = donorMat.color;
            col.a = 0f;
            m.color = col;
            return m;
        }

        // The piece's geometry across: the median from its vehicle lanes, and the squeeze for narrow.
        class MdGeom
        {
            public float hw, M, E, s, M2, inner, inner2, lo, hi, nodeLo, nodeHi;

            public float Warp(float x)
            {
                if (s <= 0f) return x;
                float ax = Mathf.Abs(x), sg = x < 0f ? -1f : 1f;
                if (ax <= M) ax = ax * (M - s) / M;                        // the median shrinks by s each side
                else if (ax <= E) ax -= s;                                  // the lanes move whole
                else if (ax < hw && hw > E) ax -= s * (hw - ax) / (hw - E); // the outer shoulder takes up the rest
                return sg * ax;
            }
        }

        static bool MdVehicleLane(NetInfo.Lane l)
        {
            return (l.m_laneType & (NetInfo.LaneType.Vehicle | NetInfo.LaneType.TransportVehicle)) != 0 &&
                   (l.m_vehicleType & VehicleInfo.VehicleType.Car) != 0;
        }

        static MdGeom MdGeometry(NetInfo info, float narrow)
        {
            MdGeom g = new MdGeom();
            g.hw = info.m_halfWidth;
            g.M = float.MaxValue; g.E = 0f; g.inner = 0f;
            float innerAbs = float.MaxValue;
            bool any = false;
            foreach (NetInfo.Lane l in info.m_lanes ?? new NetInfo.Lane[0])
            {
                if (!MdVehicleLane(l)) continue;
                any = true;
                float a = Mathf.Abs(l.m_position);
                g.M = Mathf.Min(g.M, a - l.m_width * 0.5f);
                g.E = Mathf.Max(g.E, a + l.m_width * 0.5f);
                if (a < innerAbs) { innerAbs = a; g.inner = a; }
            }
            if (!any || g.M <= 0f) return null;   // a one-way or lane-less piece: not ours to change
            g.s = Mathf.Max(0f, Mathf.Min(narrow, g.M - 0.6f));   // keep at least 0.6 m each side of the middle
            g.M2 = g.M - g.s;
            g.inner2 = g.Warp(g.inner);
            // the bounds the game gives a segment and a node mesh (NetInfo.InitSegmentInfo, InitNodeInfo)
            g.lo = info.m_minHeight - info.m_maxSlope * 64f - 10f;
            g.hi = info.m_maxHeight + info.m_maxSlope * 64f + 10f;
            g.nodeLo = info.m_minHeight - 10f;
            g.nodeHi = info.m_maxHeight + 10f;
            return g;
        }

        static T MdCopy<T>(T o) where T : new()
        {
            T c = new T();
            foreach (FieldInfo f in typeof(T).GetFields(BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic))
                f.SetValue(c, f.GetValue(o));
            return c;
        }

        // Changes one piece. Returns its originals (for MdState), or null if nothing was changed.
        static object[] MdApplyOne(NetInfo info, MdSettings st, Material donorMat, Rect box, StringBuilder r, out bool laneMoved)
        {
            laneMoved = false;
            MdGeom g = MdGeometry(info, st.narrow);
            if (g == null) { r.Append(",\"skipped\":\"no two-way vehicle lanes\""); return null; }
            if (info.m_segments == null) { r.Append(",\"skipped\":\"no segment entries\""); return null; }
            int nl = info.m_lanes.Length;
            NetLaneProps[] oProps = new NetLaneProps[nl];
            float[] oPos = new float[nl];
            for (int i = 0; i < nl; i++) { oProps[i] = info.m_lanes[i].m_laneProps; oPos[i] = info.m_lanes[i].m_position; }
            object[] orig = new object[] { info.m_segments, info.m_nodes, oProps, oPos, info.m_netLayers, new List<UnityEngine.Object>(), null };
            List<UnityEngine.Object> made = (List<UnityEngine.Object>)orig[5];

            r.Append(",\"halfWidth\":").Append(F(g.hw)).Append(",\"medianHalf\":").Append(F(g.M))
             .Append(",\"lanesOuterEdge\":").Append(F(g.E)).Append(",\"innerLane\":").Append(F(g.inner))
             .Append(",\"narrow\":").Append(F(g.s)).Append(",\"medianEdgeToEdge\":").Append(F(2f * g.M2));

            // lanes: move them in (narrow), and leave the median props out
            int propsGone = 0;
            StringBuilder gone = new StringBuilder();
            for (int i = 0; i < nl; i++)
            {
                NetInfo.Lane l = info.m_lanes[i];
                if (g.s > 0f) { l.m_position = g.Warp(oPos[i]); laneMoved = true; }
                NetLaneProps lp = l.m_laneProps;
                if (lp == null || lp.m_props == null || st.props == "none") continue;
                bool back = (l.m_finalDirection & NetInfo.Direction.Both) == NetInfo.Direction.Backward ||
                            (l.m_finalDirection & NetInfo.Direction.AvoidBoth) == NetInfo.Direction.AvoidForward;
                List<NetLaneProps.Prop> keep = new List<NetLaneProps.Prop>();
                foreach (NetLaneProps.Prop p in lp.m_props)
                {
                    if (p == null) continue;
                    float x = l.m_position + (back ? -p.m_position.x : p.m_position.x);
                    bool inMedian = Mathf.Abs(x) <= g.M2 + st.tol;
                    if (inMedian && (st.props == "all" || !MdIsLight(p)))
                    {
                        propsGone++;
                        gone.Append(gone.Length > 0 ? "," : "").Append(Q(MdPropName(p) + " @" + F(x)));
                        continue;
                    }
                    keep.Add(p);
                }
                if (keep.Count != lp.m_props.Length)
                {
                    // a copy for this lane alone: the props asset may be shared by other pieces
                    NetLaneProps c = ScriptableObject.CreateInstance<NetLaneProps>();
                    c.name = lp.name + " " + MdTag;
                    c.m_props = keep.ToArray();
                    l.m_laneProps = c;
                    made.Add(c);
                }
            }
            r.Append(",\"propsLeftOut\":[").Append(gone).Append("]");

            // segment entries
            List<NetInfo.Segment> segs = new List<NetInfo.Segment>();
            float roadY = float.NaN;
            int roadLayer = info.m_prefabDataLayer;
            r.Append(",\"segments\":[");
            for (int i = 0; i < info.m_segments.Length; i++)
            {
                NetInfo.Segment s = info.m_segments[i];
                if (i > 0) r.Append(",");
                r.Append("{\"mesh\":").Append(Q(s.m_segmentMesh != null ? s.m_segmentMesh.name : null));
                if (st.entries && MdWhollyInMedian(s.m_segmentMesh, g, st))
                {
                    r.Append(",\"leftOut\":true}");
                    continue;
                }
                float sy;
                Mesh m = MdProcess(s.m_segmentMesh, g, st, g.lo, g.hi, r, out sy);
                if (float.IsNaN(roadY) && !float.IsNaN(sy) && s.m_layer == info.m_prefabDataLayer) roadY = sy;
                if (m != null)
                {
                    NetInfo.Segment c = MdCopy(s);
                    c.m_segmentMesh = m;
                    made.Add(m);
                    segs.Add(c);
                }
                else segs.Add(s);
                r.Append("}");
            }
            r.Append("]");
            if (float.IsNaN(roadY)) roadY = 0f;
            r.Append(",\"carriagewayY\":").Append(F(roadY));

            // the barrier
            if (st.barrier && donorMat != null)
            {
                Mesh bm = MdBarrierMesh(info.m_segmentLength, roadY, box, st);
                bm.bounds = new Bounds(new Vector3(0f, (g.lo + g.hi) * 0.5f, 0f), new Vector3(128f, g.hi - g.lo, 128f));
                NetInfo.Segment bs = new NetInfo.Segment();
                bs.m_mesh = bm;
                bs.m_segmentMesh = bm;
                bs.m_material = donorMat;
                // as NetInfo.InitSegmentInfo makes m_segmentMaterial
                bs.m_segmentMaterial = MdSegmentMaterial(donorMat);
                string tag = donorMat.GetTag("NetType", false);
                bs.m_requireSurfaceMaps = tag == "TerrainSurface";
                bs.m_requireHeightMap = tag == "Fence";
                bs.m_layer = roadLayer;
                bs.m_lodMesh = null;
                bs.m_lodMaterial = null;
                bs.m_combinedLod = null;
                bs.m_lodRenderDistance = 100000f;   // NetInfo.RefreshLevelOfDetail's value with no LOD mesh
                made.Add(bm);
                made.Add(bs.m_segmentMaterial);
                segs.Add(bs);
                info.m_netLayers |= 1 << roadLayer;
                r.Append(",\"barrier\":{\"vertices\":").Append(bm.vertexCount).Append(",\"donorNetType\":").Append(Q(tag)).Append("}");
            }
            else r.Append(",\"barrier\":null");

            // node entries
            List<NetInfo.Node> nodes = new List<NetInfo.Node>();
            r.Append(",\"nodes\":[");
            if (info.m_nodes != null)
                for (int i = 0; i < info.m_nodes.Length; i++)
                {
                    NetInfo.Node n = info.m_nodes[i];
                    if (i > 0) r.Append(",");
                    r.Append("{\"mesh\":").Append(Q(n.m_nodeMesh != null ? n.m_nodeMesh.name : null));
                    if (st.entries && MdWhollyInMedian(n.m_nodeMesh, g, st))
                    {
                        r.Append(",\"leftOut\":true}");
                        continue;
                    }
                    float sy;
                    Mesh m = MdProcess(n.m_nodeMesh, g, st, g.nodeLo, g.nodeHi, r, out sy);
                    if (m != null)
                    {
                        NetInfo.Node c = MdCopy(n);
                        c.m_nodeMesh = m;
                        made.Add(m);
                        nodes.Add(c);
                    }
                    else nodes.Add(n);
                    r.Append("}");
                }
            r.Append("]");

            // replace each array in one step, so the renderer never sees half of it
            info.m_segments = segs.ToArray();
            if (info.m_nodes != null) info.m_nodes = nodes.ToArray();
            return orig;
        }

        static string MdPropName(NetLaneProps.Prop p)
        {
            if (p.m_prop != null) return p.m_prop.name;
            if (p.m_tree != null) return p.m_tree.name;
            return "(none)";
        }

        static bool MdIsLight(NetLaneProps.Prop p)
        {
            string n = MdPropName(p).ToLowerInvariant();
            if (n.Contains("light") || n.Contains("lamp")) return true;
            PropInfo pi = p.m_finalProp != null ? p.m_finalProp : p.m_prop;
            if (pi != null && pi.m_effects != null)
                foreach (PropInfo.Effect e in pi.m_effects)
                    if (e.m_effect is LightEffect) return true;
            return false;
        }

        // ---- meshes ----

        class MdMesh
        {
            public Vector3[] v, n;
            public Vector4[] t;
            public Vector2[] uv, uv2, uv3, uv4;
            public Color32[] c;
            public int[][] tris;
        }

        // A mesh's data, or null if it cannot be read (Unity returns empty arrays for a mesh that is
        // not readable, and logs an error).
        static MdMesh MdRead(Mesh m)
        {
            if (m == null) return null;
            try
            {
                MdMesh d = new MdMesh();
                d.v = m.vertices;
                if (d.v == null || d.v.Length == 0) return null;
                int nv = d.v.Length;
                d.n = MdOk(m.normals, nv);
                d.t = MdOk(m.tangents, nv);
                d.uv = MdOk(m.uv, nv);
                d.uv2 = MdOk(m.uv2, nv);
                d.uv3 = MdOk(m.uv3, nv);
                d.uv4 = MdOk(m.uv4, nv);
                d.c = MdOk(m.colors32, nv);
                d.tris = new int[m.subMeshCount][];
                for (int i = 0; i < d.tris.Length; i++) d.tris[i] = m.GetTriangles(i);
                return d;
            }
            catch (Exception) { return null; }
        }

        static T[] MdOk<T>(T[] a, int n) { return a != null && a.Length == n ? a : null; }

        static bool MdWhollyInMedian(Mesh m, MdGeom g, MdSettings st)
        {
            MdMesh d = MdRead(m);
            if (d == null) return false;
            foreach (Vector3 p in d.v) if (Mathf.Abs(g.Warp(p.x)) > g.M2 + st.tol) return false;
            return true;
        }

        // The carriageway's height beside the median: the middle value of the upward vertices
        // between 0.3 and 2 m outside the median's edge. NaN if there are none.
        static float MdSurfaceY(MdMesh d, float M)
        {
            List<float> ys = new List<float>();
            for (int i = 0; i < d.v.Length; i++)
            {
                float ax = Mathf.Abs(d.v[i].x);
                if (ax < M + 0.3f || ax > M + 2f) continue;
                if (d.n != null && d.n[i].y < 0.9f) continue;
                ys.Add(d.v[i].y);
            }
            if (ys.Count == 0) return float.NaN;
            ys.Sort();
            return ys[ys.Count / 2];
        }

        // Squeezes (narrow), cuts the raised median out of and fills a road mesh. Returns the new mesh,
        // or null if nothing needed changing. surfaceY is the carriageway height found (NaN if none).
        static Mesh MdProcess(Mesh src, MdGeom g, MdSettings st, float lo, float hi, StringBuilder r, out float surfaceY)
        {
            surfaceY = float.NaN;
            MdMesh d = MdRead(src);
            if (d == null) { r.Append(",\"readable\":false"); return null; }
            bool changed = false;
            if (g.s > 0f)
            {
                for (int i = 0; i < d.v.Length; i++) d.v[i].x = g.Warp(d.v[i].x);
                changed = true;
            }
            float sy = MdSurfaceY(d, g.M2);
            surfaceY = sy;
            r.Append(",\"vertices\":").Append(d.v.Length).Append(",\"surfaceY\":").Append(float.IsNaN(sy) ? "null" : F(sy));
            if (st.strip && !float.IsNaN(sy) && d.tris.Length > 0)
            {
                // how far out the median's raised parts reach
                float X = st.fillhalf;
                if (X <= 0f)
                {
                    int[] t0 = d.tris[0];
                    for (int k = 0; k + 2 < t0.Length; k += 3)
                    {
                        Vector3 a = d.v[t0[k]], b = d.v[t0[k + 1]], c = d.v[t0[k + 2]];
                        float mx = Mathf.Max(Mathf.Abs(a.x), Mathf.Max(Mathf.Abs(b.x), Mathf.Abs(c.x)));
                        if (mx > g.M2 + st.tol) continue;
                        if (Mathf.Max(a.y, Mathf.Max(b.y, c.y)) > sy + st.raise) X = Mathf.Max(X, mx);
                    }
                }
                int dropped = 0;
                if (X > 0f)
                {
                    // leave out every upward part of the median (all corners within X and not below
                    // the carriageway): grass, kerbs, rails; the deck underneath stays
                    for (int s = 0; s < d.tris.Length; s++)
                    {
                        int[] t = d.tris[s];
                        List<int> keep = new List<int>(t.Length);
                        for (int k = 0; k + 2 < t.Length; k += 3)
                        {
                            bool cut = true;
                            for (int q = 0; q < 3 && cut; q++)
                            {
                                Vector3 p = d.v[t[k + q]];
                                if (Mathf.Abs(p.x) > X + 0.01f || p.y < sy - 0.05f) cut = false;
                            }
                            if (cut) { dropped++; continue; }
                            keep.Add(t[k]); keep.Add(t[k + 1]); keep.Add(t[k + 2]);
                        }
                        d.tris[s] = keep.ToArray();
                    }
                }
                r.Append(",\"medianCutTo\":").Append(F(X)).Append(",\"trianglesCut\":").Append(dropped);
                if (dropped > 0)
                {
                    changed = true;
                    if (st.fill) MdFill(d, X, sy - st.filldrop, g.inner2, sy, st.sides, r);
                }
            }
            if (!changed) return null;

            Mesh m = new Mesh();
            m.name = src.name + " " + MdTag;
            m.vertices = d.v;
            if (d.n != null) m.normals = d.n;
            if (d.t != null) m.tangents = d.t;
            if (d.uv != null) m.uv = d.uv;
            if (d.uv2 != null) m.uv2 = d.uv2;
            if (d.uv3 != null) m.uv3 = d.uv3;
            if (d.uv4 != null) m.uv4 = d.uv4;
            if (d.c != null) m.colors32 = d.c;
            m.subMeshCount = d.tris.Length;
            for (int s = 0; s < d.tris.Length; s++) m.SetTriangles(d.tris[s], s);
            m.bounds = new Bounds(new Vector3(0f, (lo + hi) * 0.5f, 0f), new Vector3(128f, hi - lo, 128f));
            return m;
        }

        // Adds a flat strip from -X to X at height y over the mesh's length to submesh 0, textured at
        // the asphalt point (the middle of the inner lane at the carriageway's height sy).
        static void MdFill(MdMesh d, float X, float y, float innerX, float sy, int sides, StringBuilder r)
        {
            int sample;
            Vector2 auv;
            bool found = MdAsphalt(d, innerX, sy, out auv, out sample);
            r.Append(",\"fill\":{\"halfWidth\":").Append(F(X)).Append(",\"y\":").Append(F(y))
             .Append(",\"asphaltUv\":").Append(found ? "[" + F(auv.x) + "," + F(auv.y) + "]" : "null");
            if (!found) { r.Append(",\"skipped\":\"no asphalt found at the inner lane\"}"); return; }
            float z0 = float.MaxValue, z1 = float.MinValue;
            foreach (Vector3 p in d.v) { z0 = Mathf.Min(z0, p.z); z1 = Mathf.Max(z1, p.z); }
            int nv = d.v.Length, add = 2 * MdRings;
            Vector3[] v = new Vector3[nv + add];
            Array.Copy(d.v, v, nv);
            for (int k = 0; k < MdRings; k++)
            {
                float z = Mathf.Lerp(z0, z1, k / (MdRings - 1f));
                v[nv + 2 * k] = new Vector3(-X, y, z);
                v[nv + 2 * k + 1] = new Vector3(X, y, z);
            }
            d.v = v;
            d.n = MdGrow(d.n, nv, add, Vector3.up);
            d.t = MdGrow(d.t, nv, add, d.t != null ? d.t[sample] : new Vector4(1f, 0f, 0f, 1f));
            d.uv = MdGrow(d.uv, nv, add, auv);
            d.uv2 = MdGrow(d.uv2, nv, add, d.uv2 != null ? d.uv2[sample] : Vector2.zero);
            d.uv3 = MdGrow(d.uv3, nv, add, d.uv3 != null ? d.uv3[sample] : Vector2.zero);
            d.uv4 = MdGrow(d.uv4, nv, add, d.uv4 != null ? d.uv4[sample] : Vector2.zero);
            d.c = MdGrow(d.c, nv, add, d.c != null ? d.c[sample] : new Color32(255, 255, 255, 255));
            List<int> t = new List<int>(d.tris[0]);
            for (int k = 0; k + 1 < MdRings; k++)
            {
                int a = nv + 2 * k, b = a + 1, c = a + 3, e = a + 2;   // a, b at this ring; e, c at the next
                MdTri(t, a, c, b, sides);
                MdTri(t, a, e, c, sides);
            }
            d.tris[0] = t.ToArray();
            r.Append(",\"vertices\":").Append(add).Append("}");
        }

        static T[] MdGrow<T>(T[] a, int n, int add, T fillValue)
        {
            if (a == null) return null;
            T[] b = new T[n + add];
            Array.Copy(a, b, n);
            for (int i = n; i < n + add; i++) b[i] = fillValue;
            return b;
        }

        // One triangle, wound so that cross(b - a, c - a) points out of the face (Unity's front face,
        // clockwise as seen from outside), and with sides 2 the same triangle wound the other way.
        static void MdTri(List<int> t, int a, int b, int c, int sides)
        {
            t.Add(a); t.Add(b); t.Add(c);
            if (sides == 2) { t.Add(a); t.Add(c); t.Add(b); }
        }

        // The texture point of the asphalt at (x, z) = (+-innerX, 0) on the carriageway's upward
        // triangles, by barycentric weights; sample is a vertex of that triangle (or the nearest
        // upward vertex) whose other channels the fill copies.
        static bool MdAsphalt(MdMesh d, float innerX, float sy, out Vector2 uv, out int sample)
        {
            uv = Vector2.zero;
            sample = -1;
            if (d.uv == null || d.tris.Length == 0) return false;
            int[] t = d.tris[0];
            for (int side = 0; side < 2; side++)
            {
                float px = side == 0 ? innerX : -innerX, pz = 0f;
                for (int k = 0; k + 2 < t.Length; k += 3)
                {
                    Vector3 a = d.v[t[k]], b = d.v[t[k + 1]], c = d.v[t[k + 2]];
                    if (Mathf.Abs(a.y - sy) > 0.05f || Mathf.Abs(b.y - sy) > 0.05f || Mathf.Abs(c.y - sy) > 0.05f) continue;
                    float x0 = b.x - a.x, z0 = b.z - a.z, x1 = c.x - a.x, z1 = c.z - a.z, x2 = px - a.x, z2 = pz - a.z;
                    float den = x0 * z1 - x1 * z0;
                    if (Mathf.Abs(den) < 1e-6f) continue;
                    float wb = (x2 * z1 - x1 * z2) / den, wc = (x0 * z2 - x2 * z0) / den, wa = 1f - wb - wc;
                    if (wa < -1e-4f || wb < -1e-4f || wc < -1e-4f) continue;
                    uv = d.uv[t[k]] * wa + d.uv[t[k + 1]] * wb + d.uv[t[k + 2]] * wc;
                    sample = t[k];
                    return true;
                }
            }
            float best = float.MaxValue;
            for (int i = 0; i < d.v.Length; i++)
            {
                if (Mathf.Abs(d.v[i].y - sy) > 0.05f || (d.n != null && d.n[i].y < 0.9f)) continue;
                float e = Mathf.Abs(Mathf.Abs(d.v[i].x) - innerX) + Mathf.Abs(d.v[i].z) * 0.1f;
                if (e < best) { best = e; sample = i; }
            }
            if (sample < 0) return false;
            uv = d.uv[sample];
            return true;
        }

        // The box of texture coordinates of a mesh's parapet vertices (|x| > halfWidth - 0.6 and
        // y > 0.4 m, above the deck); returns how many there were.
        static int MdParapetUv(Mesh m, float hw, out Rect box)
        {
            box = new Rect(0f, 0f, 0f, 0f);
            MdMesh d = MdRead(m);
            if (d == null || d.uv == null) return 0;
            float u0 = float.MaxValue, v0 = float.MaxValue, u1 = float.MinValue, v1 = float.MinValue;
            int n = 0;
            for (int i = 0; i < d.v.Length; i++)
            {
                if (Mathf.Abs(d.v[i].x) <= hw - 0.6f || d.v[i].y <= 0.4f) continue;
                Vector2 p = d.uv[i];
                u0 = Mathf.Min(u0, p.x); v0 = Mathf.Min(v0, p.y); u1 = Mathf.Max(u1, p.x); v1 = Mathf.Max(v1, p.y);
                n++;
            }
            if (n > 0) box = Rect.MinMaxRect(u0, v0, u1, v1);
            return n;
        }

        // The barrier: an F-shape profile (Design A's numbers: base 0.80 m wide with a 0.08 m toe,
        // the slope to 0.33 m, the face to 0.81 m, a 0.24 m top), scaled to width and height, swept
        // along z from -L/2 to L/2 in 16 steps, with flat end caps. Each face has its own vertices so
        // its edges are hard. u runs round the profile across the texture box, v along the length.
        static Mesh MdBarrierMesh(float L, float y0, Rect box, MdSettings st)
        {
            float sx = st.width / 0.8f, sy = st.height / 0.81f;
            float[] hx = { -0.40f, -0.35f, -0.20f, -0.12f, 0.12f, 0.20f, 0.35f, 0.40f };
            float[] hy = { 0f, 0.08f, 0.33f, 0.81f, 0.81f, 0.33f, 0.08f, 0f };
            int np = hx.Length;
            Vector2[] P = new Vector2[np];
            float[] s = new float[np];
            for (int i = 0; i < np; i++)
            {
                P[i] = new Vector2(hx[i] * sx, y0 + hy[i] * sy);
                if (i > 0) s[i] = s[i - 1] + (P[i] - P[i - 1]).magnitude;
            }
            float S = s[np - 1];
            List<Vector3> v = new List<Vector3>();
            List<Vector3> n = new List<Vector3>();
            List<Vector4> tg = new List<Vector4>();
            List<Vector2> uv = new List<Vector2>();
            List<int> t = new List<int>();
            for (int f = 0; f + 1 < np; f++)
            {
                Vector2 a = P[f], b = P[f + 1], dd = (b - a).normalized;
                Vector3 nn = new Vector3(-dd.y, dd.x, 0f);   // outward: the profile runs up the left, over and down the right
                Vector4 tt = new Vector4(dd.x, dd.y, 0f, 1f);
                int bi = v.Count;
                for (int k = 0; k < MdRings; k++)
                {
                    float frac = k / (MdRings - 1f), z = -L * 0.5f + L * frac, vv = box.yMin + box.height * frac;
                    v.Add(new Vector3(a.x, a.y, z)); uv.Add(new Vector2(box.xMin + box.width * s[f] / S, vv));
                    v.Add(new Vector3(b.x, b.y, z)); uv.Add(new Vector2(box.xMin + box.width * s[f + 1] / S, vv));
                    n.Add(nn); n.Add(nn); tg.Add(tt); tg.Add(tt);
                }
                for (int k = 0; k + 1 < MdRings; k++)
                {
                    int i0 = bi + 2 * k, i1 = i0 + 1, i2 = i0 + 3, i3 = i0 + 2;   // a, b at ring k; b, a at ring k + 1
                    MdTri(t, i0, i2, i1, st.sides);
                    MdTri(t, i0, i3, i2, st.sides);
                }
            }
            for (int end = 0; end < 2; end++)
            {
                float z = end == 0 ? -L * 0.5f : L * 0.5f;
                Vector3 nn = new Vector3(0f, 0f, end == 0 ? -1f : 1f);
                int bi = v.Count;
                for (int i = 0; i < np; i++)
                {
                    v.Add(new Vector3(P[i].x, P[i].y, z));
                    uv.Add(new Vector2(box.xMin + box.width * s[i] / S, end == 0 ? box.yMin : box.yMax));
                    n.Add(nn);
                    tg.Add(new Vector4(1f, 0f, 0f, 1f));
                }
                // the profile is clockwise seen from -z, so a fan from its first point faces -z
                for (int k = 1; k + 1 < np; k++)
                {
                    if (end == 0) MdTri(t, bi, bi + k, bi + k + 1, st.sides);
                    else MdTri(t, bi, bi + k + 1, bi + k, st.sides);
                }
            }
            Mesh m = new Mesh();
            m.name = MdTag + " barrier";
            m.vertices = v.ToArray();
            m.normals = n.ToArray();
            m.tangents = tg.ToArray();
            m.uv = uv.ToArray();
            Color32[] c = new Color32[v.Count];
            for (int i = 0; i < c.Length; i++) c[i] = new Color32(255, 255, 255, 255);   // white, as NetInfo fills in for a mesh with none
            m.colors32 = c;
            m.triangles = t.ToArray();
            return m;
        }

        // ---- refreshing ----

        // Asks the renderer to redo every segment of these pieces and the nodes at their ends
        // (NetManager.UpdateSegmentRenderer / UpdateNodeRenderer with their render groups). If lanes
        // moved, the simulation thread redoes their lanes first (NetSegment.UpdateLanes, loading true
        // as RoadBaseAI calls it), then the renderer again, since props follow the lanes.
        static void MdRefresh(List<NetInfo> infos, bool lanes)
        {
            NetManager nm = NetManager.instance;
            List<ushort> segs = new List<ushort>();
            for (uint i = 1; i < nm.m_segments.m_size; i++)
            {
                if ((nm.m_segments.m_buffer[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo info = nm.m_segments.m_buffer[i].Info;
                if (info == null || !infos.Contains(info)) continue;
                segs.Add((ushort)i);
            }
            foreach (ushort id in segs)
            {
                nm.UpdateSegmentRenderer(id, true);
                nm.UpdateNodeRenderer(nm.m_segments.m_buffer[id].m_startNode, true);
                nm.UpdateNodeRenderer(nm.m_segments.m_buffer[id].m_endNode, true);
            }
            if (lanes && segs.Count > 0)
            {
                SimulationManager.instance.AddAction(delegate
                {
                    foreach (ushort id in segs)
                    {
                        nm.m_segments.m_buffer[id].UpdateLanes(id, true);
                        nm.UpdateSegmentRenderer(id, true);
                    }
                });
            }
        }

        // ---- dump ----

        static string MdDump(string filter)
        {
            List<NetInfo> infos = new List<NetInfo>();
            if (filter == null)
            {
                foreach (string f in MdFamilies)
                    foreach (string v in new string[] { "_Data", " E", " B", " S", " T" })
                    {
                        NetInfo i = PrefabCollection<NetInfo>.FindLoaded(f + v);
                        if (i != null) infos.Add(i);
                    }
                NetInfo d = PrefabCollection<NetInfo>.FindLoaded(MdDonorName);
                if (d != null) infos.Add(d);
            }
            else
            {
                int n = PrefabCollection<NetInfo>.LoadedCount();
                for (uint k = 0; k < n; k++)
                {
                    NetInfo i = PrefabCollection<NetInfo>.GetLoaded(k);
                    if (i != null && i.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) >= 0) infos.Add(i);
                }
            }
            Hashtable h = MdState();
            StringBuilder b = new StringBuilder();
            for (int k = 0; k < infos.Count; k++)
            {
                NetInfo info = infos[k];
                object[] orig = h[info] as object[];
                if (k > 0) b.Append(",");
                b.Append("{\"name\":").Append(Q(info.name)).Append(",\"changedNow\":").Append(orig != null ? "true" : "false")
                 .Append(",\"halfWidth\":").Append(F(info.m_halfWidth)).Append(",\"segmentLength\":").Append(F(info.m_segmentLength))
                 .Append(",\"minHeight\":").Append(F(info.m_minHeight)).Append(",\"maxHeight\":").Append(F(info.m_maxHeight))
                 .Append(",\"prefabDataLayer\":").Append(info.m_prefabDataLayer).Append(",\"netLayers\":").Append(info.m_netLayers)
                 .Append(",\"color\":").Append(Q(info.m_color.ToString()));
                MdGeom g = MdGeometry(info, 0f);
                if (g != null) b.Append(",\"medianHalf\":").Append(F(g.M)).Append(",\"lanesOuterEdge\":").Append(F(g.E)).Append(",\"innerLane\":").Append(F(g.inner));
                Rect pr;
                if (info.name == MdDonorName && info.m_segments != null && info.m_segments.Length > 0)
                {
                    int c = MdParapetUv(info.m_segments[0].m_mesh, info.m_halfWidth, out pr);
                    b.Append(",\"parapetVertices\":").Append(c).Append(",\"parapetUv\":[").Append(F(pr.xMin)).Append(",").Append(F(pr.yMin))
                     .Append(",").Append(F(pr.xMax)).Append(",").Append(F(pr.yMax)).Append("]");
                }
                // what the pack made, even while changed
                NetInfo.Segment[] segs = orig != null ? (NetInfo.Segment[])orig[0] : info.m_segments;
                NetInfo.Node[] nodes = orig != null ? (NetInfo.Node[])orig[1] : info.m_nodes;
                NetLaneProps[] props = orig != null ? (NetLaneProps[])orig[2] : null;
                float[] pos = orig != null ? (float[])orig[3] : null;
                b.Append(",\"segments\":[");
                if (segs != null)
                    for (int i = 0; i < segs.Length; i++)
                    {
                        NetInfo.Segment s = segs[i];
                        if (i > 0) b.Append(",");
                        b.Append("{").Append(MdMeshJson(s.m_segmentMesh ?? s.m_mesh, g)).Append(",\"lodMesh\":").Append(Q(s.m_lodMesh != null ? s.m_lodMesh.name : null))
                         .Append(",").Append(MdMaterialJson(s.m_material))
                         .Append(",\"layer\":").Append(s.m_layer).Append(",\"lodRenderDistance\":").Append(F(s.m_lodRenderDistance))
                         .Append(",\"requireSurfaceMaps\":").Append(s.m_requireSurfaceMaps ? "true" : "false")
                         .Append(",\"forwardRequired\":").Append(Q(s.m_forwardRequired.ToString())).Append(",\"forwardForbidden\":").Append(Q(s.m_forwardForbidden.ToString()))
                         .Append(",\"backwardRequired\":").Append(Q(s.m_backwardRequired.ToString())).Append(",\"backwardForbidden\":").Append(Q(s.m_backwardForbidden.ToString()))
                         .Append(",\"disableBendNodes\":").Append(s.m_disableBendNodes ? "true" : "false").Append("}");
                    }
                b.Append("],\"nodes\":[");
                if (nodes != null)
                    for (int i = 0; i < nodes.Length; i++)
                    {
                        NetInfo.Node n = nodes[i];
                        if (i > 0) b.Append(",");
                        b.Append("{").Append(MdMeshJson(n.m_nodeMesh ?? n.m_mesh, g)).Append(",\"lodMesh\":").Append(Q(n.m_lodMesh != null ? n.m_lodMesh.name : null))
                         .Append(",").Append(MdMaterialJson(n.m_material))
                         .Append(",\"layer\":").Append(n.m_layer)
                         .Append(",\"flagsRequired\":").Append(Q(n.m_flagsRequired.ToString())).Append(",\"flagsForbidden\":").Append(Q(n.m_flagsForbidden.ToString()))
                         .Append(",\"connectGroup\":").Append(Q(n.m_connectGroup.ToString())).Append(",\"directConnect\":").Append(n.m_directConnect ? "true" : "false").Append("}");
                    }
                b.Append("],\"lanes\":[");
                if (info.m_lanes != null)
                    for (int i = 0; i < info.m_lanes.Length; i++)
                    {
                        NetInfo.Lane l = info.m_lanes[i];
                        NetLaneProps lp = props != null ? props[i] : l.m_laneProps;
                        if (i > 0) b.Append(",");
                        b.Append("{\"position\":").Append(F(pos != null ? pos[i] : l.m_position)).Append(",\"width\":").Append(F(l.m_width))
                         .Append(",\"verticalOffset\":").Append(F(l.m_verticalOffset))
                         .Append(",\"laneType\":").Append(Q(l.m_laneType.ToString())).Append(",\"vehicleType\":").Append(Q(l.m_vehicleType.ToString()))
                         .Append(",\"direction\":").Append(Q(l.m_direction.ToString())).Append(",\"finalDirection\":").Append(Q(l.m_finalDirection.ToString()))
                         .Append(",\"laneProps\":").Append(Q(lp != null ? lp.name : null)).Append(",\"props\":[");
                        if (lp != null && lp.m_props != null)
                            for (int j = 0; j < lp.m_props.Length; j++)
                            {
                                NetLaneProps.Prop p = lp.m_props[j];
                                if (j > 0) b.Append(",");
                                b.Append("{\"name\":").Append(Q(p == null ? null : MdPropName(p)));
                                if (p != null)
                                    b.Append(",\"tree\":").Append(p.m_tree != null ? "true" : "false").Append(",\"light\":").Append(MdIsLight(p) ? "true" : "false")
                                     .Append(",\"position\":").Append(V(p.m_position)).Append(",\"angle\":").Append(F(p.m_angle))
                                     .Append(",\"repeatDistance\":").Append(F(p.m_repeatDistance)).Append(",\"segmentOffset\":").Append(F(p.m_segmentOffset))
                                     .Append(",\"probability\":").Append(p.m_probability);
                                b.Append("}");
                            }
                        b.Append("]}");
                    }
                b.Append("]}");
            }
            return b.ToString();
        }

        static string MdMaterialJson(Material m)
        {
            if (m == null) return "\"material\":null";
            Texture tex = m.mainTexture;
            return "\"material\":{\"name\":" + Q(m.name) + ",\"shader\":" + Q(m.shader != null ? m.shader.name : null) +
                   ",\"netType\":" + Q(m.GetTag("NetType", false)) + ",\"mainTexture\":" + Q(tex != null ? tex.name : null) +
                   ",\"textureSize\":" + (tex != null ? "[" + tex.width + "," + tex.height + "]" : "null") + ",\"color\":" + Q(m.color.ToString()) + "}";
        }

        // a mesh's name and ranges, and with the piece's geometry its carriageway height, its raised
        // median triangles and how far out they reach
        static string MdMeshJson(Mesh m, MdGeom g)
        {
            if (m == null) return "\"mesh\":null";
            StringBuilder b = new StringBuilder("\"mesh\":").Append(Q(m.name));
            MdMesh d = MdRead(m);
            if (d == null) return b.Append(",\"readable\":false").ToString();
            Vector3 lo = d.v[0], hi = d.v[0];
            foreach (Vector3 p in d.v) { lo = Vector3.Min(lo, p); hi = Vector3.Max(hi, p); }
            int tris = 0;
            foreach (int[] t in d.tris) tris += t.Length / 3;
            b.Append(",\"readable\":true,\"vertices\":").Append(d.v.Length).Append(",\"triangles\":").Append(tris)
             .Append(",\"subMeshes\":").Append(d.tris.Length).Append(",\"min\":").Append(V(lo)).Append(",\"max\":").Append(V(hi))
             .Append(",\"channels\":\"").Append(d.n != null ? "n" : "").Append(d.t != null ? "t" : "").Append(d.uv != null ? "u" : "")
             .Append(d.uv2 != null ? "2" : "").Append(d.uv3 != null ? "3" : "").Append(d.uv4 != null ? "4" : "").Append(d.c != null ? "c" : "").Append("\"");
            if (g != null)
            {
                float sy = MdSurfaceY(d, g.M);
                int raised = 0, flat = 0;
                float X = 0f;
                if (!float.IsNaN(sy) && d.tris.Length > 0)
                {
                    int[] t0 = d.tris[0];
                    for (int k = 0; k + 2 < t0.Length; k += 3)
                    {
                        Vector3 a = d.v[t0[k]], bb = d.v[t0[k + 1]], c = d.v[t0[k + 2]];
                        float mx = Mathf.Max(Mathf.Abs(a.x), Mathf.Max(Mathf.Abs(bb.x), Mathf.Abs(c.x)));
                        if (mx > g.M + 0.15f) continue;
                        float my = Mathf.Max(a.y, Mathf.Max(bb.y, c.y));
                        if (my > sy + 0.04f) { raised++; X = Mathf.Max(X, mx); }
                        else if (Mathf.Min(a.y, Mathf.Min(bb.y, c.y)) >= sy - 0.05f) flat++;
                    }
                }
                b.Append(",\"surfaceY\":").Append(float.IsNaN(sy) ? "null" : F(sy)).Append(",\"medianRaisedTriangles\":").Append(raised)
                 .Append(",\"medianFlatTriangles\":").Append(flat).Append(",\"raisedReach\":").Append(F(X));
            }
            return b.ToString();
        }
    }
}
