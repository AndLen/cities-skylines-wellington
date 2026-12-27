// nodectl: drive the Node Controller Renewal mod (workshop 2472062376) from our scripts.
//
//   nodectl near X Z [R]                  nodes within R metres (default 40) with their segments
//                                         and whether Node Controller holds data for them
//   nodectl get N [N ...]                 Node Controller's own XML for each node (null if none)
//   nodectl set N key=value [...]         change a node and its segment ends
//   nodectl reset N [N ...]               drop Node Controller's data, so the game's own node returns
//   nodectl saved                         the Node Controller XML in the map's serializable data,
//                                         as the last save (or load) left it
//
// Keys for set. A bare key is the node: T (or type) = Middle, Bend, Stretch, Crossing, UTurn,
// Custom, End or the number. A junction of three or more segments can only be Custom.
// A segment key is SEG.KEY, where SEG is a segment id or * for every segment end at the node.
// KEY is one of Node Controller's own XML attributes or its long name:
//   O offset, RA rotate, S shift, SA slope, TA twist, ST stretch, DH deltaheight,
//   NM nomarkings, FNL nodeless, CL collision, FS followslope, M mode (0 flat, 1 slope,
//   2 free form), KD keepdefaults. Setting O also sets KD=0, as Node Controller's panel does.
//
// How it works: Node Controller keeps one NodeData per node in Manager's buffer, writes the whole
// buffer to the map as XML ("NodeController", gzipped) when the map is saved, and reads it back
// with Manager.FromXml. set takes the node's XML from NodeData.ToXml (making the data first with
// GetOrCreateNodeData if there is none), changes the attributes, drops the node from the buffer
// with Manager.ReleaseNodeImplementationPrefix and hands the XML back to Manager.FromXml, the same
// path a save takes on load. So whatever set leaves is exactly what a save keeps.
// Everything goes through reflection, so the bridge builds and runs without Node Controller.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const BindingFlags NcAll = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static | BindingFlags.Instance;

        class NcApi
        {
            public Assembly Asm;
            public Type ManagerT, OptionsT, MapT, XElementT;
            public object Manager;
        }

        static NcApi NcFind()
        {
            NcApi a = new NcApi();
            foreach (Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t = null;
                try { t = asm.GetType("NodeController.Manager", false); } catch { }
                if (t != null && a.Asm == null) { a.Asm = asm; a.ManagerT = t; }
            }
            if (a.Asm == null) throw new Exception("Node Controller Renewal is not loaded");
            a.OptionsT = a.Asm.GetType("NodeController.Manager+Options", true);
            a.MapT = a.Asm.GetType("ModsCommon.Utilities.NetObjectsMap", true);
            Type sm = a.Asm.GetType("ModsCommon.SingletonManager`1", true).MakeGenericType(a.ManagerT);
            a.Manager = sm.GetProperty("Instance", NcAll).GetValue(null, null);
            // XElement comes from whichever System.Xml.Linq Node Controller was bound to
            foreach (AssemblyName r in a.Asm.GetReferencedAssemblies())
                if (r.Name == "System.Xml.Linq") a.XElementT = Assembly.Load(r).GetType("System.Xml.Linq.XElement", true);
            if (a.XElementT == null) throw new Exception("cannot find System.Xml.Linq");
            return a;
        }

        static object NcTryGet(NcApi a, ushort node)
        {
            object[] p = new object[] { node, null };
            bool got = (bool)a.ManagerT.GetMethod("TryGetNodeData", NcAll).Invoke(a.Manager, p);
            return got ? p[1] : null;
        }

        static object NcGetOrCreate(NcApi a, ushort node)
        {
            // CreateThis | UpdateThisNow | UpdateThisLater: not UpdateNearbyLater, which with CreateThis
            // also makes default data for every neighbouring node
            object opts = Enum.ToObject(a.OptionsT, 7);
            return a.ManagerT.GetMethod("GetOrCreateNodeData", NcAll).Invoke(a.Manager, new object[] { node, opts });
        }

        static string NcXml(object data)
        {
            if (data == null) return null;
            object x = data.GetType().GetMethod("ToXml", NcAll, null, Type.EmptyTypes, null).Invoke(data, null);
            return x.ToString();
        }

        static void NcLoadXml(NcApi a, ushort node, string nodeXml)
        {
            // XElement.Parse itself fails on the game's Mono (a missing XmlReaderSettings setter), so
            // use Node Controller's own XmlExtension.Parse, which its loader uses for saved maps
            MethodInfo parse = null;
            foreach (MethodInfo m in a.Asm.GetType("ModsCommon.Utilities.XmlExtension", true).GetMethods(NcAll))
                if (m.Name == "Parse" && m.GetParameters().Length == 2 && m.GetParameters()[0].ParameterType == typeof(string))
                    parse = m;
            object root = parse.Invoke(null, new object[] { "<NodeController>" + nodeXml + "</NodeController>",
                Enum.ToObject(parse.GetParameters()[1].ParameterType, 0) });
            a.ManagerT.GetMethod("ReleaseNodeImplementationPrefix", NcAll).Invoke(null, new object[] { node });
            object map = Activator.CreateInstance(a.MapT, new object[] { false });
            a.ManagerT.GetMethod("FromXml", NcAll).Invoke(a.Manager, new object[] { root, map, false });
        }

        static readonly Dictionary<string, string> NcKeys = new Dictionary<string, string>
        {
            { "offset", "O" }, { "rotate", "RA" }, { "shift", "S" }, { "slope", "SA" }, { "twist", "TA" },
            { "stretch", "ST" }, { "deltaheight", "DH" }, { "nomarkings", "NM" }, { "nodeless", "FNL" },
            { "collision", "CL" }, { "followslope", "FS" }, { "mode", "M" }, { "keepdefaults", "KD" },
        };
        static readonly string[] NcTypes = { "Middle", "Bend", "Stretch", "Crossing", "UTurn", "Custom", "End" };

        // set or add one attribute in the first tag that the pattern finds
        static string NcSetAttr(string xml, Regex tag, string key, string value, out bool found)
        {
            Match m = tag.Match(xml);
            found = m.Success;
            if (!m.Success) return xml;
            string t = m.Value;
            Regex attr = new Regex("\\s" + Regex.Escape(key) + "=\"[^\"]*\"");
            string nt = attr.IsMatch(t) ? attr.Replace(t, " " + key + "=\"" + value + "\"", 1)
                : t.Insert(t.EndsWith("/>") ? t.Length - 2 : t.Length - 1, " " + key + "=\"" + value + "\"");
            return xml.Substring(0, m.Index) + nt + xml.Substring(m.Index + m.Length);
        }

        static string NcNodeJson(NcApi a, ushort id)
        {
            NetNode n = NetManager.instance.m_nodes.m_buffer[id];
            StringBuilder sb = new StringBuilder("{\"id\":" + id + ",\"pos\":" + V(n.m_position)
                + ",\"flags\":" + Q(n.m_flags.ToString()) + ",\"segments\":[");
            bool first = true;
            for (int i = 0; i < 8; i++)
            {
                ushort s = n.GetSegment(i);
                if (s == 0) continue;
                NetSegment seg = NetManager.instance.m_segments.m_buffer[s];
                bool start = seg.m_startNode == id;
                if (!first) sb.Append(',');
                first = false;
                sb.Append("{\"id\":" + s + ",\"prefab\":" + Q(seg.Info != null ? seg.Info.name : null)
                    + ",\"start\":" + (start ? "true" : "false")
                    + ",\"other\":" + (start ? seg.m_endNode : seg.m_startNode)
                    + ",\"dir\":" + V(start ? seg.m_startDirection : seg.m_endDirection) + "}");
            }
            object data = a != null ? NcTryGet(a, id) : null;
            string type = null;
            if (data != null) type = data.GetType().GetProperty("Type", NcAll).GetValue(data, null).ToString();
            return sb.Append("],\"nc\":" + (data != null ? "true" : "false") + ",\"ncType\":" + Q(type)
                + ",\"xml\":" + Q(NcXml(data)) + "}").ToString();
        }

        static void Cmd_nodectl(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try { Answer(outPath, NodeCtl(args)); }
                catch (Exception e)
                {
                    Exception inner = e is TargetInvocationException && e.InnerException != null ? e.InnerException : e;
                    Answer(outPath, Fail(inner.ToString()));
                }
            });
        }

        static float NcSideLane(NetSegment segment, bool isStartNode, bool invert, bool left)
        {
            bool flag3 = isStartNode ^ invert;
            NetInfo info = segment.Info;
            int[] order = (int[])info.m_sortedLanes.Clone();
            if (!(flag3 ^ !left)) Array.Reverse(order);
            const VehicleInfo.VehicleType kinds = VehicleInfo.VehicleType.Car | VehicleInfo.VehicleType.Metro
                | VehicleInfo.VehicleType.Train | VehicleInfo.VehicleType.Bicycle | VehicleInfo.VehicleType.Tram
                | VehicleInfo.VehicleType.Monorail | VehicleInfo.VehicleType.Trolleybus;
            foreach (int item in order)
            {
                NetInfo.Lane lane = info.m_lanes[item];
                if ((lane.m_vehicleType & kinds) != 0)
                    return (flag3 ? -1f : 1f) * lane.m_position + (left ? 0.5f : -0.5f) * lane.m_width;
            }
            return 0f;
        }

        static string NodeCtl(string[] args)
        {
            if (args.Length == 0) return Fail("nodectl near|get|set|reset|saved");
            string sub = args[0];
            NcApi a = NcFind();
            NetManager nm = NetManager.instance;

            if (sub == "near")
            {
                float x = P(args[1]), z = P(args[2]), r = args.Length > 3 ? P(args[3]) : 40f;
                var found = new List<KeyValuePair<float, ushort>>();
                for (int i = 1; i < nm.m_nodes.m_size; i++)
                {
                    NetNode n = nm.m_nodes.m_buffer[i];
                    if ((n.m_flags & NetNode.Flags.Created) == 0) continue;
                    float d = Mathf.Sqrt((n.m_position.x - x) * (n.m_position.x - x) + (n.m_position.z - z) * (n.m_position.z - z));
                    if (d <= r) found.Add(new KeyValuePair<float, ushort>(d, (ushort)i));
                }
                found.Sort((p, q) => p.Key.CompareTo(q.Key));
                StringBuilder sb = new StringBuilder("{\"ok\":true,\"nodes\":[");
                for (int i = 0; i < found.Count; i++)
                {
                    if (i > 0) sb.Append(',');
                    string j = NcNodeJson(a, found[i].Value);
                    sb.Append(j.Substring(0, j.Length - 1) + ",\"dist\":" + F(found[i].Key) + "}");
                }
                return sb.Append("]}").ToString();
            }
            if (sub == "get")
            {
                StringBuilder sb = new StringBuilder("{\"ok\":true,\"nodes\":[");
                for (int i = 1; i < args.Length; i++)
                {
                    if (i > 1) sb.Append(',');
                    sb.Append(NcNodeJson(a, ushort.Parse(args[i])));
                }
                return sb.Append("]}").ToString();
            }
            if (sub == "reset")
            {
                MethodInfo rel = a.ManagerT.GetMethod("ReleaseNodeImplementationPrefix", NcAll);
                for (int i = 1; i < args.Length; i++)
                {
                    ushort id = ushort.Parse(args[i]);
                    rel.Invoke(null, new object[] { id });
                    nm.UpdateNode(id);
                }
                return "{\"ok\":true,\"reset\":" + (args.Length - 1) + "}";
            }
            if (sub == "set")
            {
                ushort id = ushort.Parse(args[1]);
                if ((nm.m_nodes.m_buffer[id].m_flags & NetNode.Flags.Created) == 0) return Fail("node " + id + " does not exist");
                object data = NcGetOrCreate(a, id);
                if (data == null) return Fail("Node Controller would not take node " + id);
                string xml = NcXml(data);
                string before = xml;
                var notes = new List<string>();
                for (int i = 2; i < args.Length; i++)
                {
                    int eq = args[i].IndexOf('=');
                    if (eq < 0) { notes.Add("no = in " + args[i]); continue; }
                    string key = args[i].Substring(0, eq), val = args[i].Substring(eq + 1);
                    int dot = key.IndexOf('.');
                    bool found;
                    if (dot < 0)
                    {
                        if (key != "T" && key.ToLowerInvariant() != "type") { notes.Add("unknown node key " + key); continue; }
                        int ti = Array.FindIndex(NcTypes, s => s.ToLowerInvariant() == val.ToLowerInvariant());
                        if (ti < 0) ti = int.Parse(val);
                        xml = NcSetAttr(xml, new Regex("<N\\s[^>]*>"), "T", ti.ToString(), out found);
                        continue;
                    }
                    string seg = key.Substring(0, dot), k = key.Substring(dot + 1);
                    string code;
                    if (NcKeys.TryGetValue(k.ToLowerInvariant(), out code)) k = code;
                    if (val == "true") val = "1";
                    if (val == "false") val = "0";
                    var segs = new List<string>();
                    if (seg == "*")
                        foreach (Match m in new Regex("<SE\\s[^>]*\\sId=\"(\\d+)\"|<SE\\sId=\"(\\d+)\"").Matches(xml))
                            segs.Add(m.Groups[1].Success ? m.Groups[1].Value : m.Groups[2].Value);
                    else segs.Add(seg);
                    foreach (string s in segs)
                    {
                        Regex tag = new Regex("<SE\\s(?:[^>]*\\s)?Id=\"" + s + "\"[^>]*>");
                        xml = NcSetAttr(xml, tag, k, val, out found);
                        if (!found) { notes.Add("segment " + s + " is not at node " + id); continue; }
                        if (k == "O") xml = NcSetAttr(xml, tag, "KD", "0", out found);
                    }
                }
                NcLoadXml(a, id, xml);
                object after = NcTryGet(a, id);
                StringBuilder nb = new StringBuilder("[");
                for (int i = 0; i < notes.Count; i++) nb.Append(i > 0 ? "," : "").Append(Q(notes[i]));
                return "{\"ok\":true,\"node\":" + id + ",\"before\":" + Q(before) + ",\"sent\":" + Q(xml)
                    + ",\"after\":" + Q(NcXml(after)) + ",\"notes\":" + nb.Append(']') + "}";
            }
            if (sub == "sides")
            {
                // each segment end's outer lane edges, as Node Controller's align tool works them out
                // (AlignSegmentEndsToolMode.GetSideLane, at stretch 1): the shift that lines end E's
                // side e up with end H's side h is (e == h ? 1 : -1) * (H's shift + side(H, h)) - side(E, e)
                ushort id = ushort.Parse(args[1]);
                NetNode node = nm.m_nodes.m_buffer[id];
                StringBuilder sb = new StringBuilder("{\"ok\":true,\"node\":" + id + ",\"ends\":[");
                int n = 0;
                for (int s = 0; s < 8; s++)
                {
                    ushort sid = node.GetSegment(s);
                    if (sid == 0) continue;
                    NetSegment seg = nm.m_segments.m_buffer[sid];
                    bool start = seg.m_startNode == id;
                    bool inv = (seg.m_flags & NetSegment.Flags.Invert) != 0;
                    if (n++ > 0) sb.Append(',');
                    sb.Append("{\"segment\":").Append(sid).Append(",\"prefab\":").Append(Q(seg.Info.name))
                      .Append(",\"start\":").Append(start ? "true" : "false")
                      .Append(",\"left\":").Append(F(NcSideLane(seg, start, inv, true)))
                      .Append(",\"right\":").Append(F(NcSideLane(seg, start, inv, false)))
                      .Append(",\"dir\":[").Append(F(start ? seg.m_startDirection.x : seg.m_endDirection.x)).Append(',')
                      .Append(F(start ? seg.m_startDirection.z : seg.m_endDirection.z)).Append("]}");
                }
                return sb.Append("]}").ToString();
            }
            if (sub == "saved")
            {
                byte[] raw = null;
                var store = SimulationManager.instance.m_serializableDataStorage;
                lock (store) { if (store.ContainsKey("NodeController")) raw = store["NodeController"]; }
                if (raw == null) return "{\"ok\":true,\"bytes\":0,\"xml\":null}";
                using (var ms = new System.IO.MemoryStream(raw))
                using (var gz = new System.IO.Compression.GZipStream(ms, System.IO.Compression.CompressionMode.Decompress))
                using (var rd = new System.IO.StreamReader(gz, Encoding.UTF8))
                    return "{\"ok\":true,\"bytes\":" + raw.Length + ",\"xml\":" + Q(rd.ReadToEnd()) + "}";
            }
            return Fail("unknown nodectl command " + sub);
        }
    }
}
