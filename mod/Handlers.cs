// The commands Wellington Bridge runs. The bridge mod loads this library from
// WellingtonBridge\handlers and reloads it whenever a newer copy appears, so these can change
// while the game is running. See Bridge.cs for how command files arrive.
//
// A command file's first line is the command and its arguments, separated by spaces. Some
// commands read data from the lines after it. Every answer is one JSON object with "ok".
//
// Written for C# 3 and .NET 3.5, which is what the game's Mono runtime supports.

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Text;
using ColossalFramework;
using ColossalFramework.UI;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const string Version = "6";
        static readonly CultureInfo Inv = CultureInfo.InvariantCulture;

        // Jobs that must wait some frames on the main thread, such as a screenshot.
        class Job { public int Frames; public Func<bool> Step; }
        static readonly List<Job> jobs = new List<Job>();

        public static void Tick()
        {
            // A job belongs to the level it was started in. The bridge now keeps this library
            // over a level change, so drop what is still waiting when the level goes away.
            if (jobs.Count > 0 && NoLevel() != null)
            {
                Debug.Log("[WellingtonBridge] dropped " + jobs.Count + " waiting job(s): " + NoLevel());
                jobs.Clear();
                return;
            }
            for (int i = jobs.Count - 1; i >= 0; i--)
            {
                Job j = jobs[i];
                if (--j.Frames > 0) continue;
                bool done;
                try { done = j.Step(); }
                catch (Exception e) { Debug.Log("[WellingtonBridge] job failed: " + e); done = true; }
                if (done) jobs.RemoveAt(i); else j.Frames = 1;
            }
        }

        public static void Handle(string[] lines, string outPath)
        {
            string[] head = lines.Length > 0 ? lines[0].Trim().Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries) : new string[0];
            string cmd = head.Length > 0 ? head[0] : "";
            string[] args = new string[Math.Max(0, head.Length - 1)];
            Array.Copy(head, 1, args, 0, args.Length);
            // With no map or city loaded (the main menu, or a level still loading) the game's
            // managers are missing or half made, so only the commands that expect that may run.
            string noLevel = NoLevel();
            if (noLevel != null && cmd != "ping" && cmd != "fps" && cmd != "newgame" && cmd != "loadgame" && cmd != "editmap"
                && cmd != "plugins" && cmd != "pluginenable")
            {
                Answer(outPath, Fail(noLevel + "; " + cmd + " needs a loaded map or city"));
                return;
            }
            switch (cmd)
            {
                case "ping": Answer(outPath, Ping()); break;
                case "prefabs": Answer(outPath, Prefabs(args.Length > 0 ? string.Join(" ", args) : "")); break;
                case "dump": Answer(outPath, Dump()); break;
                case "netinfo": Answer(outPath, NetInfoDump()); break;
                case "build": Build(lines, outPath); break;
                case "clear": Clear(args, outPath); break;
                case "remove": Remove(args, outPath); break;
                case "trees": Answer(outPath, ListInfos<TreeInfo>(args.Length > 0 ? string.Join(" ", args) : "")); break;
                case "props": Answer(outPath, ListInfos<PropInfo>(args.Length > 0 ? string.Join(" ", args) : "")); break;
                case "plant": Plant(lines, outPath); break;
                case "cleartrees": ClearTrees(args, outPath); break;
                case "shot": Shot(args, outPath); break;
                default:
                    // commands in the other Handlers*.cs files: a static method named Cmd_<command>
                    // taking (string[] args, string[] lines, string outPath)
                    System.Reflection.MethodInfo m = typeof(Handlers).GetMethod("Cmd_" + cmd,
                        System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic);
                    if (m != null) m.Invoke(null, new object[] { args, lines, outPath });
                    else Answer(outPath, "{\"ok\":false,\"error\":" + Q("unknown command: " + cmd) + "}");
                    break;
            }
        }

        // ---- helpers ----

        static void Answer(string path, string text)
        {
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, text, new UTF8Encoding(false));
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
        }

        static string Q(string s)
        {
            if (s == null) return "null";
            StringBuilder b = new StringBuilder("\"");
            foreach (char c in s)
            {
                if (c == '"') b.Append("\\\"");
                else if (c == '\\') b.Append("\\\\");
                else if (c < ' ') b.Append("\\u").Append(((int)c).ToString("x4"));
                else b.Append(c);
            }
            return b.Append('"').ToString();
        }

        static string F(float v) { return v.ToString("0.###", Inv); }
        static string V(Vector3 v) { return "[" + F(v.x) + "," + F(v.y) + "," + F(v.z) + "]"; }
        static float P(string s) { return float.Parse(s, Inv); }

        static float Ground(float x, float z)
        {
            return TerrainManager.instance.SampleRawHeightSmooth(new Vector3(x, 0, z));
        }

        static string Fail(string message) { return "{\"ok\":false,\"error\":" + Q(message) + "}"; }

        // ---- ping: what state the game is in ----

        // Why no map or city is loaded, or null if one is. LoadingManager.m_loadingComplete is
        // set at the end of LoadLevelComplete and cleared when a load, an unload or the intro
        // starts; m_currentlyLoading is true from LoadLevel until then.
        static string NoLevel()
        {
            if (!Singleton<LoadingManager>.exists) return "the game has not started";
            LoadingManager lm = Singleton<LoadingManager>.instance;
            if (lm.m_currentlyLoading) return "the game is loading";
            if (!lm.m_loadingComplete) return "no map or city is loaded (main menu)";
            if (!Singleton<ToolManager>.exists || ToolManager.instance.m_properties == null) return "the game is loading";
            return null;
        }

        // mode is "Game" in a city and "MapEditor" in the editor (ToolManager's m_mode, which
        // LoadingWrapper.currentMode reads too), "MainMenu" with nothing loaded and "Loading"
        // while a level loads. In those two the level's fields are left out.
        static string Ping()
        {
            string noLevel = NoLevel();
            if (noLevel != null)
            {
                bool loading = noLevel == "the game is loading";
                return "{\"ok\":true,\"handlers\":" + Q(Version)
                    + ",\"mode\":" + Q(loading ? "Loading" : "MainMenu")
                    + ",\"loading\":" + (loading ? "true" : "false") + "}";
            }
            SimulationManager sm = SimulationManager.instance;
            NetManager nm = NetManager.instance;
            GameAreaManager am = GameAreaManager.instance;
            return "{\"ok\":true,\"handlers\":" + Q(Version)
                + ",\"mode\":" + Q(ToolManager.instance.m_properties.m_mode.ToString())
                + ",\"loading\":false"
                + ",\"city\":" + Q(sm.m_metaData != null ? sm.m_metaData.m_CityName : null)
                + ",\"map\":" + Q(sm.m_metaData != null ? sm.m_metaData.m_MapName : null)
                + ",\"gameId\":" + Q(sm.m_metaData != null ? sm.m_metaData.m_gameInstanceIdentifier : null)
                + ",\"mapPackage\":" + Q(sm.m_metaData != null ? sm.m_metaData.m_mapEditorMapPackage : null)
                + ",\"paused\":" + (sm.SimulationPaused ? "true" : "false")
                + ",\"invertTraffic\":" + Q(sm.m_metaData != null ? sm.m_metaData.m_invertTraffic.ToString() : null)
                + ",\"tiles\":" + am.m_areaCount + ",\"tileGrid\":" + am.m_areaGrid.Length
                + ",\"nodes\":" + nm.m_nodeCount + ",\"segments\":" + nm.m_segmentCount + "}";
        }

        // ---- prefabs: the network pieces the game has loaded ----

        static string Prefabs(string filter)
        {
            StringBuilder b = new StringBuilder("{\"ok\":true,\"prefabs\":[");
            bool first = true;
            int n = PrefabCollection<NetInfo>.LoadedCount();
            for (uint i = 0; i < n; i++)
            {
                NetInfo info = PrefabCollection<NetInfo>.GetLoaded(i);
                if (info == null) continue;
                if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                if (!first) b.Append(",");
                first = false;
                b.Append("{\"name\":").Append(Q(info.name))
                 .Append(",\"ai\":").Append(Q(info.m_netAI != null ? info.m_netAI.GetType().Name : null))
                 .Append(",\"class\":").Append(Q(info.m_class != null ? info.m_class.name : null))
                 .Append(",\"halfWidth\":").Append(F(info.m_halfWidth))
                 .Append(",\"forwardLanes\":").Append(info.m_forwardVehicleLaneCount)
                 .Append(",\"backwardLanes\":").Append(info.m_backwardVehicleLaneCount)
                 .Append("}");
            }
            return b.Append("]}").ToString();
        }

        // ---- netinfo: terrain and geometry settings of the road and rail pieces ----

        static readonly string[] NetInfoWords = { "Highway", "Road", "Train Track", "Avenue", "Oneway", "Street", "Ramp" };

        static bool NetInfoWanted(string name)
        {
            foreach (string w in NetInfoWords)
                if (name.IndexOf(w, StringComparison.OrdinalIgnoreCase) >= 0) return true;
            return false;
        }

        // Writes every instance field (public and private, up the class chain) that is a number,
        // flag, enum, string, vector or a reference to another prefab, so nothing is missed.
        static void ReflectFields(StringBuilder b, object obj, ref bool first)
        {
            for (Type t = obj.GetType(); t != null && t != typeof(object) && t != typeof(UnityEngine.Object)
                 && t != typeof(MonoBehaviour) && t != typeof(Behaviour) && t != typeof(Component); t = t.BaseType)
            {
                System.Reflection.FieldInfo[] fields = t.GetFields(System.Reflection.BindingFlags.Instance
                    | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic
                    | System.Reflection.BindingFlags.DeclaredOnly);
                foreach (System.Reflection.FieldInfo f in fields)
                {
                    string v = FieldJson(f.GetValue(obj), f.FieldType);
                    if (v == null) continue;
                    if (!first) b.Append(",");
                    first = false;
                    b.Append(Q(f.Name)).Append(":").Append(v);
                }
            }
        }

        static string FieldJson(object o, Type ft)
        {
            if (o == null) return ft.IsValueType ? null : "null";
            if (o is bool) return (bool)o ? "true" : "false";
            if (o is float) return F((float)o);
            if (o is double) return ((double)o).ToString("0.###", Inv);
            if (o is int || o is uint || o is short || o is ushort || o is byte || o is sbyte || o is long || o is ulong)
                return Convert.ToString(o, Inv);
            if (o is Enum) return Q(o.ToString());
            if (o is string) return Q((string)o);
            if (o is Vector3) return V((Vector3)o);
            if (o is PrefabInfo) return Q(((PrefabInfo)o).name);
            Array arr = o as Array;
            if (arr != null && typeof(PrefabInfo).IsAssignableFrom(ft.GetElementType()))
            {
                StringBuilder b = new StringBuilder("[");
                for (int i = 0; i < arr.Length; i++)
                {
                    if (i > 0) b.Append(",");
                    PrefabInfo p = arr.GetValue(i) as PrefabInfo;
                    b.Append(Q(p != null ? p.name : null));
                }
                return b.Append("]").ToString();
            }
            return null;
        }

        static string NetInfoDump()
        {
            StringBuilder b = new StringBuilder("{\"ok\":true,\"prefabs\":[");
            bool firstPrefab = true;
            int n = PrefabCollection<NetInfo>.LoadedCount();
            for (uint i = 0; i < n; i++)
            {
                NetInfo info = PrefabCollection<NetInfo>.GetLoaded(i);
                if (info == null || !NetInfoWanted(info.name)) continue;
                if (!firstPrefab) b.Append(",");
                firstPrefab = false;
                b.Append("{\"name\":").Append(Q(info.name))
                 .Append(",\"ai\":").Append(Q(info.m_netAI != null ? info.m_netAI.GetType().Name : null))
                 .Append(",\"class\":").Append(Q(info.m_class != null ? info.m_class.name : null))
                 .Append(",\"forwardLanes\":").Append(info.m_forwardVehicleLaneCount)
                 .Append(",\"backwardLanes\":").Append(info.m_backwardVehicleLaneCount)
                 .Append(",\"laneCount\":").Append(info.m_lanes != null ? info.m_lanes.Length : 0);
                if (info.m_netAI != null)
                {
                    try
                    {
                        int mn, mx;
                        info.m_netAI.GetElevationLimits(out mn, out mx);
                        b.Append(",\"elevationMin\":").Append(mn).Append(",\"elevationMax\":").Append(mx);
                    }
                    catch (Exception) { }
                }
                b.Append(",\"info\":{");
                bool first = true;
                ReflectFields(b, info, ref first);
                b.Append("},\"aiFields\":{");
                first = true;
                if (info.m_netAI != null) ReflectFields(b, info.m_netAI, ref first);
                b.Append("}}");
            }
            return b.Append("]}").ToString();
        }

        // ---- dump: every node and segment, with the way each vehicle lane runs ----

        static bool IsVehicleLane(NetInfo.Lane lane)
        {
            return (lane.m_laneType & (NetInfo.LaneType.Vehicle | NetInfo.LaneType.TransportVehicle)) != 0;
        }

        static string Dump()
        {
            NetManager nm = NetManager.instance;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            NetSegment[] segs = nm.m_segments.m_buffer;
            NetLane[] lanes = nm.m_lanes.m_buffer;
            StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":[");
            bool first = true;
            for (int i = 1; i < nodes.Length; i++)
            {
                if ((nodes[i].m_flags & NetNode.Flags.Created) == 0) continue;
                NetInfo info = nodes[i].Info;
                Vector3 p = nodes[i].m_position;
                if (!first) b.Append(",");
                first = false;
                b.Append("{\"id\":").Append(i)
                 .Append(",\"prefab\":").Append(Q(info != null ? info.name : null))
                 .Append(",\"pos\":").Append(V(p))
                 .Append(",\"ground\":").Append(F(Ground(p.x, p.z)))
                 .Append(",\"elevation\":").Append(nodes[i].m_elevation)
                 .Append(",\"flags\":").Append(Q(nodes[i].m_flags.ToString()))
                 .Append("}");
            }
            b.Append("],\"segments\":[");
            first = true;
            for (int i = 1; i < segs.Length; i++)
            {
                if ((segs[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo info = segs[i].Info;
                bool invert = (segs[i].m_flags & NetSegment.Flags.Invert) != 0;
                if (!first) b.Append(",");
                first = false;
                b.Append("{\"id\":").Append(i)
                 .Append(",\"prefab\":").Append(Q(info != null ? info.name : null))
                 .Append(",\"a\":").Append(segs[i].m_startNode)
                 .Append(",\"b\":").Append(segs[i].m_endNode)
                 .Append(",\"startDir\":").Append(V(segs[i].m_startDirection))
                 .Append(",\"endDir\":").Append(V(segs[i].m_endDirection))
                 .Append(",\"flags\":").Append(Q(segs[i].m_flags.ToString()));
                // the centreline as the game draws it: a Bezier curve from start to end node
                Vector3 pa = nodes[segs[i].m_startNode].m_position, pd = nodes[segs[i].m_endNode].m_position, pb, pc;
                NetSegment.CalculateMiddlePoints(pa, segs[i].m_startDirection, pd, segs[i].m_endDirection,
                    true, true, out pb, out pc);
                b.Append(",\"bez\":[").Append(V(pa)).Append(",").Append(V(pb)).Append(",")
                 .Append(V(pc)).Append(",").Append(V(pd)).Append("]")
                 .Append(",\"halfWidth\":").Append(info != null ? F(info.m_halfWidth) : "0")
                 .Append(",\"lanes\":[");
                // each vehicle lane as [from x, from z, to x, to z] in the way traffic drives,
                // or with "both" when traffic drives both ways along it
                uint laneId = segs[i].m_lanes;
                bool firstLane = true;
                for (int k = 0; info != null && k < info.m_lanes.Length && laneId != 0; k++)
                {
                    NetInfo.Lane lane = info.m_lanes[k];
                    if (IsVehicleLane(lane))
                    {
                        NetInfo.Direction d = lane.m_finalDirection;
                        bool fw = (d & NetInfo.Direction.Forward) != 0;
                        bool bw = (d & NetInfo.Direction.Backward) != 0;
                        if (invert) { bool t = fw; fw = bw; bw = t; }
                        Vector3 a = lanes[laneId].m_bezier.a, z = lanes[laneId].m_bezier.d;
                        if (!fw && bw) { Vector3 t = a; a = z; z = t; }
                        if (!firstLane) b.Append(",");
                        firstLane = false;
                        b.Append("[").Append(F(a.x)).Append(",").Append(F(a.z)).Append(",")
                         .Append(F(z.x)).Append(",").Append(F(z.z))
                         .Append(fw && bw ? ",\"both\"]" : "]");
                    }
                    laneId = lanes[laneId].m_nextLane;
                }
                b.Append("]}");
            }
            return b.Append("]}").ToString();
        }

        // ---- build: make nodes and segments ----
        //
        // Data lines after the command:
        //   N key x y z prefab name                   make a node
        //   E key nodeId                              use a node already in the game
        //   X key segId x z                           split a segment already in the game at the
        //                                             point of its curve nearest (x, z) and use
        //                                             the new node
        //   P key U|G|E                               mark it underground, on the ground or elevated
        //   S keyA keyB invert sx sy sz ex ey ez prefab name
        // The prefab name runs to the end of the line, since names have spaces. Node lines come
        // before the segments that use them. Keys are the caller's own labels.

        static string Rest(string[] parts, int from)
        {
            return string.Join(" ", parts, from, parts.Length - from);
        }

        static void Build(string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                NetManager nm = NetManager.instance;
                SimulationManager sm = SimulationManager.instance;
                Dictionary<string, ushort> ids = new Dictionary<string, ushort>();
                Dictionary<string, NetInfo> infos = new Dictionary<string, NetInfo>();
                List<string> errors = new List<string>();
                int madeNodes = 0, madeSegs = 0;
                StringBuilder map = new StringBuilder();
                StringBuilder segList = new StringBuilder();
                for (int li = 1; li < lines.Length; li++)
                {
                    string line = lines[li].Trim();
                    if (line.Length == 0) continue;
                    string[] p = line.Split(' ');
                    try
                    {
                        if (p[0] == "N")
                        {
                            NetInfo info = Find(infos, Rest(p, 5));
                            if (info == null) { errors.Add("line " + li + ": no prefab " + Rest(p, 5)); continue; }
                            Vector3 pos = new Vector3(P(p[2]), P(p[3]), P(p[4]));
                            ushort id;
                            if (!nm.CreateNode(out id, ref sm.m_randomizer, info, pos, sm.m_currentBuildIndex))
                            { errors.Add("line " + li + ": node not created"); continue; }
                            BumpBuildIndex(sm);
                            ids[p[1]] = id;
                            madeNodes++;
                            if (map.Length > 0) map.Append(",");
                            map.Append(Q(p[1])).Append(":").Append(id);
                        }
                        else if (p[0] == "E")
                        {
                            // E key nodeId: use a node already in the game
                            ushort id = ushort.Parse(p[2], Inv);
                            if ((nm.m_nodes.m_buffer[id].m_flags & NetNode.Flags.Created) == 0)
                            { errors.Add("line " + li + ": node " + id + " does not exist"); continue; }
                            ids[p[1]] = id;
                            if (map.Length > 0) map.Append(",");
                            map.Append(Q(p[1])).Append(":").Append(id);
                        }
                        else if (p[0] == "X")
                        {
                            // X key segId x z: split a segment already in the game at the point of its
                            // curve nearest (x, z); the new node takes the key
                            ushort id;
                            string err = SplitSegment(ushort.Parse(p[2], Inv), P(p[3]), P(p[4]), out id);
                            if (err != null) { errors.Add("line " + li + ": " + err); continue; }
                            ids[p[1]] = id;
                            madeNodes++;
                            if (map.Length > 0) map.Append(",");
                            map.Append(Q(p[1])).Append(":").Append(id);
                        }
                        else if (p[0] == "P")
                        {
                            ushort id;
                            if (!ids.TryGetValue(p[1], out id)) { errors.Add("line " + li + ": unknown node " + p[1]); continue; }
                            Vector3 pos = nm.m_nodes.m_buffer[id].m_position;
                            float h = pos.y - Ground(pos.x, pos.z);
                            NetNode.Flags f = nm.m_nodes.m_buffer[id].m_flags & ~(NetNode.Flags.Underground | NetNode.Flags.OnGround);
                            if (p[2] == "U") f |= NetNode.Flags.Underground;
                            else if (p[2] == "G") f |= NetNode.Flags.OnGround;
                            nm.m_nodes.m_buffer[id].m_flags = f;
                            nm.m_nodes.m_buffer[id].m_elevation = (byte)Mathf.Clamp(Mathf.RoundToInt(Mathf.Abs(h)), 0, 255);
                            nm.UpdateNode(id);
                        }
                        else if (p[0] == "S")
                        {
                            NetInfo info = Find(infos, Rest(p, 10));
                            if (info == null) { errors.Add("line " + li + ": no prefab " + Rest(p, 10)); continue; }
                            ushort a, z;
                            if (!ids.TryGetValue(p[1], out a) || !ids.TryGetValue(p[2], out z))
                            { errors.Add("line " + li + ": unknown node"); continue; }
                            bool invert = p[3] == "1";
                            Vector3 sd = new Vector3(P(p[4]), P(p[5]), P(p[6]));
                            Vector3 ed = new Vector3(P(p[7]), P(p[8]), P(p[9]));
                            ushort seg;
                            if (!nm.CreateSegment(out seg, ref sm.m_randomizer, info, a, z, sd, ed,
                                                  sm.m_currentBuildIndex, sm.m_currentBuildIndex, invert))
                            { errors.Add("line " + li + ": segment not created"); continue; }
                            BumpBuildIndex(sm);
                            madeSegs++;
                            if (segList.Length > 0) segList.Append(",");
                            segList.Append(seg);
                        }
                    }
                    catch (Exception e) { errors.Add("line " + li + ": " + e.Message); }
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":" + madeNodes + ",\"segments\":" + madeSegs + ",\"ids\":{");
                b.Append(map).Append("},\"segmentIds\":[").Append(segList).Append("],\"errors\":[");
                for (int i = 0; i < errors.Count && i < 200; i++) b.Append(i > 0 ? "," : "").Append(Q(errors[i]));
                b.Append("],\"errorCount\":").Append(errors.Count).Append("}");
                Answer(outPath, b.ToString());
            });
        }

        // Split a segment in two at the point of its curve nearest (x, z), keeping its prefab, its
        // Invert flag and its end directions. Returns null and the new node, or an error.
        static string SplitSegment(ushort segId, float x, float z, out ushort mid)
        {
            mid = 0;
            NetManager nm = NetManager.instance;
            SimulationManager sm = SimulationManager.instance;
            NetSegment s = nm.m_segments.m_buffer[segId];
            if ((s.m_flags & NetSegment.Flags.Created) == 0) return "segment " + segId + " does not exist";
            NetInfo info = s.Info;
            Vector3 a = nm.m_nodes.m_buffer[s.m_startNode].m_position;
            Vector3 b = nm.m_nodes.m_buffer[s.m_endNode].m_position;
            Vector3 b1, b2;
            NetSegment.CalculateMiddlePoints(a, s.m_startDirection, b, s.m_endDirection, true, true, out b1, out b2);
            ColossalFramework.Math.Bezier3 bz = new ColossalFramework.Math.Bezier3(a, b1, b2, b);
            float best = 1e30f, bt = 0.5f;
            for (int i = 1; i < 200; i++)
            {
                float t = i / 200f;
                Vector3 q = bz.Position(t);
                float d = (q.x - x) * (q.x - x) + (q.z - z) * (q.z - z);
                if (d < best) { best = d; bt = t; }
            }
            if (bt < 0.02f || bt > 0.98f) return "split point is at the segment's end; use its node instead";
            Vector3 pos = bz.Position(bt);
            Vector3 tan = bz.Tangent(bt); tan.y = 0; tan.Normalize();
            ushort startNode = s.m_startNode, endNode = s.m_endNode;
            Vector3 sd = s.m_startDirection, ed = s.m_endDirection;
            bool invert = (s.m_flags & NetSegment.Flags.Invert) != 0;
            nm.ReleaseSegment(segId, true);
            if (!nm.CreateNode(out mid, ref sm.m_randomizer, info, pos, sm.m_currentBuildIndex))
                return "node not created";
            BumpBuildIndex(sm);
            ushort s1, s2;
            if (!nm.CreateSegment(out s1, ref sm.m_randomizer, info, startNode, mid, sd, -tan,
                                  sm.m_currentBuildIndex, sm.m_currentBuildIndex, invert))
                return "first half not created";
            BumpBuildIndex(sm);
            if (!nm.CreateSegment(out s2, ref sm.m_randomizer, info, mid, endNode, tan, ed,
                                  sm.m_currentBuildIndex, sm.m_currentBuildIndex, invert))
                return "second half not created";
            BumpBuildIndex(sm);
            return null;
        }

        static NetInfo Find(Dictionary<string, NetInfo> cache, string name)
        {
            NetInfo info;
            if (!cache.TryGetValue(name, out info))
            {
                info = PrefabCollection<NetInfo>.FindLoaded(name);
                cache[name] = info;
            }
            return info;
        }

        // ---- clear: remove segments of the named prefabs, or of every prefab with "all" ----
        // Arguments are prefab names separated by "|", since names have spaces.

        static void Clear(string[] args, string outPath)
        {
            string joined = string.Join(" ", args);
            bool all = joined == "all";
            Dictionary<string, bool> names = new Dictionary<string, bool>();
            foreach (string s in joined.Split('|')) if (s.Trim().Length > 0) names[s.Trim()] = true;
            if (!all && names.Count == 0) { Answer(outPath, Fail("say which prefabs, or all")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                NetManager nm = NetManager.instance;
                int segs = 0, nodes = 0;
                NetSegment[] sb = nm.m_segments.m_buffer;
                for (int i = 1; i < sb.Length; i++)
                {
                    if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                    NetInfo info = sb[i].Info;
                    if (!all && (info == null || !names.ContainsKey(info.name))) continue;
                    nm.ReleaseSegment((ushort)i, false);
                    segs++;
                }
                NetNode[] nb = nm.m_nodes.m_buffer;
                for (int i = 1; i < nb.Length; i++)
                {
                    if ((nb[i].m_flags & NetNode.Flags.Created) == 0 || nb[i].CountSegments() > 0) continue;
                    NetInfo info = nb[i].Info;
                    if (!all && (info == null || !names.ContainsKey(info.name))) continue;
                    nm.ReleaseNode((ushort)i);
                    nodes++;
                }
                Answer(outPath, "{\"ok\":true,\"segments\":" + segs + ",\"nodes\":" + nodes + "}");
            });
        }

        // ---- trees and props ----

        static string ListInfos<T>(string filter) where T : PrefabInfo
        {
            StringBuilder b = new StringBuilder("{\"ok\":true,\"prefabs\":[");
            bool first = true;
            int n = PrefabCollection<T>.LoadedCount();
            for (uint i = 0; i < n; i++)
            {
                T info = PrefabCollection<T>.GetLoaded(i);
                if (info == null) continue;
                if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                if (!first) b.Append(",");
                first = false;
                b.Append(Q(info.name));
            }
            TreeManager tm = TreeManager.instance;
            PropManager pm = PropManager.instance;
            return b.Append("],\"trees\":").Append(tm.m_treeCount).Append(",\"props\":").Append(pm.m_propCount).Append("}").ToString();
        }

        // Data lines after the command:
        //   T x z prefab name              a tree on the ground
        //   R x z angle prefab name        a prop on the ground, angle in degrees
        static void Plant(string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                SimulationManager sm = SimulationManager.instance;
                Dictionary<string, TreeInfo> trees = new Dictionary<string, TreeInfo>();
                Dictionary<string, PropInfo> props = new Dictionary<string, PropInfo>();
                List<string> errors = new List<string>();
                int nt = 0, np = 0;
                for (int li = 1; li < lines.Length; li++)
                {
                    string line = lines[li].Trim();
                    if (line.Length == 0) continue;
                    string[] p = line.Split(' ');
                    try
                    {
                        if (p[0] == "T")
                        {
                            string name = Rest(p, 3);
                            TreeInfo info;
                            if (!trees.TryGetValue(name, out info)) { info = PrefabCollection<TreeInfo>.FindLoaded(name); trees[name] = info; }
                            if (info == null) { if (errors.Count < 50) errors.Add("no tree " + name); continue; }
                            float x = P(p[1]), z = P(p[2]);
                            uint id;
                            if (TreeManager.instance.CreateTree(out id, ref sm.m_randomizer, info, new Vector3(x, Ground(x, z), z), false)) nt++;
                            else { errors.Add("tree limit reached at line " + li); break; }
                        }
                        else if (p[0] == "R")
                        {
                            string name = Rest(p, 4);
                            PropInfo info;
                            if (!props.TryGetValue(name, out info)) { info = PrefabCollection<PropInfo>.FindLoaded(name); props[name] = info; }
                            if (info == null) { if (errors.Count < 50) errors.Add("no prop " + name); continue; }
                            float x = P(p[1]), z = P(p[2]);
                            ushort id;
                            if (PropManager.instance.CreateProp(out id, ref sm.m_randomizer, info, new Vector3(x, Ground(x, z), z),
                                                                P(p[3]) * Mathf.Deg2Rad, false)) np++;
                            else { errors.Add("prop limit reached at line " + li); break; }
                        }
                    }
                    catch (Exception e) { if (errors.Count < 50) errors.Add("line " + li + ": " + e.Message); }
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"trees\":" + nt + ",\"props\":" + np + ",\"errors\":[");
                for (int i = 0; i < errors.Count; i++) b.Append(i > 0 ? "," : "").Append(Q(errors[i]));
                b.Append("],\"treeCount\":").Append(TreeManager.instance.m_treeCount)
                 .Append(",\"propCount\":").Append(PropManager.instance.m_propCount).Append("}");
                Answer(outPath, b.ToString());
            });
        }

        // cleartrees all | cleartrees x0 z0 x1 z1   removes trees (not props) everywhere or in a box
        static void ClearTrees(string[] args, string outPath)
        {
            bool all = args.Length > 0 && args[0] == "all";
            if (!all && args.Length < 4) { Answer(outPath, Fail("cleartrees all, or cleartrees x0 z0 x1 z1")); return; }
            float x0 = 0, z0 = 0, x1 = 0, z1 = 0;
            if (!all) { x0 = P(args[0]); z0 = P(args[1]); x1 = P(args[2]); z1 = P(args[3]); }
            SimulationManager.instance.AddAction(delegate
            {
                TreeManager tm = TreeManager.instance;
                TreeInstance[] buf = tm.m_trees.m_buffer;
                int n = 0;
                for (uint i = 1; i < buf.Length; i++)
                {
                    if (buf[i].m_flags == 0) continue;
                    if (!all)
                    {
                        Vector3 p = buf[i].Position;
                        if (p.x < x0 || p.x > x1 || p.z < z0 || p.z > z1) continue;
                    }
                    tm.ReleaseTree(i);
                    n++;
                }
                Answer(outPath, "{\"ok\":true,\"removed\":" + n + "}");
            });
        }

        // ---- remove: take away the segments with these ids, and nodes left with none ----

        static void Remove(string[] args, string outPath)
        {
            List<ushort> ids = new List<ushort>();
            foreach (string a in args) ids.Add(ushort.Parse(a, Inv));
            SimulationManager.instance.AddAction(delegate
            {
                NetManager nm = NetManager.instance;
                int n = 0;
                foreach (ushort id in ids)
                {
                    if ((nm.m_segments.m_buffer[id].m_flags & NetSegment.Flags.Created) == 0) continue;
                    nm.ReleaseSegment(id, false);
                    n++;
                }
                Answer(outPath, "{\"ok\":true,\"segments\":" + n + "}");
            });
        }

        // ---- shot: move the camera and save a screenshot ----
        // shot x z distance yaw pitch path [ui] [borders]
        // distance is how far the camera sits from the point, yaw turns it (0 looks north),
        // pitch tilts it (90 looks straight down). The UI is hidden unless "ui" is given.
        // The map tile borders are hidden too unless "borders" is given: GameAreaManager draws
        // every 1920 m tile edge as a line of pale dashes on the ground (about 32 m by 9 m, one
        // every 66 m; a quarter strength inside the map in the editor), which looked like stray
        // translucent rectangles in the survey shots. The game's own SnapshotTool hides them
        // the same way (SnapshotTool.OnEnable sets BordersVisible false).

        // Turns the tile borders (and the area tool's tile colouring) off at once, without the
        // half-second fade, and gives back what to restore.
        static bool[] HideAreaOverlays()
        {
            GameAreaManager gam = GameAreaManager.instance;
            bool[] was = { gam.BordersVisible, gam.AreasVisible };
            gam.BordersVisible = false;
            gam.AreasVisible = false;
            gam.SkipFading();
            return was;
        }

        static void RestoreAreaOverlays(bool[] was)
        {
            GameAreaManager gam = GameAreaManager.instance;
            gam.BordersVisible = was[0];
            gam.AreasVisible = was[1];
            gam.SkipFading();
        }

        // UIView.Show leaves the editor's bottom bar on screen, so turn off every UI camera too
        static void ShowUi(bool on)
        {
            UIView.Show(on);
            foreach (UIView v in UnityEngine.Object.FindObjectsOfType<UIView>())
                if (v.uiCamera != null) v.uiCamera.enabled = on;
        }

        static void Shot(string[] args, string outPath)
        {
            if (args.Length < 6) { Answer(outPath, Fail("shot x z distance yaw pitch path [ui]")); return; }
            float x = P(args[0]), z = P(args[1]), dist = P(args[2]), yaw = P(args[3]), pitch = P(args[4]);
            string path = args[5];
            bool keepUi = false, keepBorders = false;
            bool clear = false;     // clear: no fog, haze or tilt-shift blur in the picture (they change across a frame, which shows in a mosaic)
            bool noon = false;      // noon: set the clock to midday first (a map opened from a city at night is dark)
            int superSize = 1;      // super=N: N times the screen's size each way (Unity's superSize)
            for (int a = 6; a < args.Length; a++)
            {
                if (args[a] == "ui") keepUi = true;
                else if (args[a] == "borders") keepBorders = true;
                else if (args[a] == "noon") noon = true;
                else if (args[a] == "clear") clear = true;
                else if (args[a].StartsWith("super=")) { int.TryParse(args[a].Substring(6), out superSize); if (superSize < 1) superSize = 1; if (superSize > 4) superSize = 4; }
            }
            CameraController cc = ToolsModifierControl.cameraController;
            // the camera is held inside the bought tiles (GameAreaManager.ClampPoint), and at a
            // large size that leaves it little room; a shot may look anywhere
            bool wasUnlimited = cc.m_unlimitedCamera;
            cc.m_unlimitedCamera = true;
            // edge scrolling moves the camera whenever the mouse cursor rests at the screen's edge,
            // and a cursor left in the corner dragged every shot to the map's edge, a few
            // thousand metres in the 20 frames a shot waits (9 to 10 December 2026). It is off
            // for the shot and put back after
            SavedBool edge = null;
            try
            {
                System.Reflection.FieldInfo ef = typeof(CameraController).GetField("m_edgeScrolling",
                    System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance);
                edge = ef != null ? ef.GetValue(cc) as SavedBool : null;
                if (edge != null && edge.value) edge.value = false; else edge = null;
            }
            catch (Exception) { edge = null; }
            if (noon)
            {
                SimulationManager sm = SimulationManager.instance;
                uint mask = SimulationManager.DAYTIME_FRAMES - 1;
                sm.m_dayTimeOffsetFrames = (SimulationManager.DAYTIME_FRAMES / 2 - sm.m_referenceFrameIndex) & mask;
            }
            List<Behaviour> hazeOff = new List<Behaviour>();
            if (clear)
            {
                foreach (FogEffect f in UnityEngine.Object.FindObjectsOfType<FogEffect>()) if (f.enabled) { f.enabled = false; hazeOff.Add(f); }
                foreach (DayNightFogEffect f in UnityEngine.Object.FindObjectsOfType<DayNightFogEffect>()) if (f.enabled) { f.enabled = false; hazeOff.Add(f); }
                foreach (TiltShiftEffect f in UnityEngine.Object.FindObjectsOfType<TiltShiftEffect>()) if (f.enabled) { f.enabled = false; hazeOff.Add(f); }
            }
            // clear also hides the "no power" and other problem icons over buildings
            bool icons = NotificationManager.instance.NotificationsVisible;
            if (clear) NotificationManager.instance.NotificationsVisible = false;
            Vector3 p = new Vector3(x, Ground(x, z), z);
            cc.m_targetPosition = p; cc.m_currentPosition = p;
            cc.m_targetSize = dist; cc.m_currentSize = dist;
            cc.m_targetAngle = new Vector2(yaw, pitch); cc.m_currentAngle = cc.m_targetAngle;
            if (!keepUi) ShowUi(false);
            bool[] areas = keepBorders ? null : HideAreaOverlays();
            if (File.Exists(path)) File.Delete(path);
            int waited = 0;
            Job job = new Job();
            job.Frames = 20;
            bool asked = false;
            job.Step = delegate
            {
                if (!asked && noon && DayNightProperties.instance != null)
                {
                    // the clock offset above is not enough in the Map Editor, where the light stayed at dusk
                    DayNightProperties.instance.m_TimeOfDay = 12f;
                    DayNightProperties.instance.Refresh();
                }
                if (!asked) { if (superSize > 1) Application.CaptureScreenshot(path, superSize); else Application.CaptureScreenshot(path); asked = true; return false; }
                waited++;
                bool there = File.Exists(path) && new FileInfo(path).Length > 0;
                if (!there && waited < 300) return false;
                if (!keepUi) ShowUi(true);
                if (areas != null) RestoreAreaOverlays(areas);
                cc.m_unlimitedCamera = wasUnlimited;
                if (edge != null) edge.value = true;
                foreach (Behaviour f in hazeOff) if (f != null) f.enabled = true;
                if (clear) NotificationManager.instance.NotificationsVisible = icons;
                Answer(outPath, there ? "{\"ok\":true,\"path\":" + Q(path) + "}" : Fail("screenshot never appeared"));
                return true;
            };
            jobs.Add(job);
        }
    }
}
