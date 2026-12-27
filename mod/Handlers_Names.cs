// Commands that give network segments their real names. The network is rebuilt often and its
// ids change each time, so segments are found by position: the caller sends the ends (or the
// midpoint) of each segment it wants named, and the segment that fits best gets the name.
//
//   names [radius]          data lines, each naming one segment, skipping segments already
//                           named earlier in the same batch:
//                             E x1 z1 x2 z2 name...   the segment between the nodes nearest
//                                                     (x1, z1) and (x2, z2), either way round,
//                                                     each within radius metres (6 by default)
//                             M x z name...           the segment whose midpoint is nearest
//                                                     (x, z), within radius
//                           The ends are the surer way: node positions come through a build
//                           exactly, while the game draws its own curve between them.
//   segname x z [radius]    the segments within radius (10 by default) of (x, z), nearest first,
//                           with their names
//   clearnames              take every custom name off, so the game's own names come back
//   namemethods [filter] [type]   methods of NetManager (or another game type) whose names
//                           contain filter, for checking the game's API
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.Collections;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const BindingFlags NmAll = BindingFlags.Instance | BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic;
        const float NmCell = 16f;

        // ---- namemethods: what the game offers for names ----

        static void Cmd_namemethods(string[] args, string[] lines, string outPath)
        {
            string filter = args.Length > 0 ? args[0] : "Name";
            Type t = typeof(NetManager);
            if (args.Length > 1)
            {
                t = typeof(NetManager).Assembly.GetType(args[1]);
                if (t == null) t = typeof(ColossalFramework.Singleton<NetManager>).Assembly.GetType(args[1]);
                if (t == null) { Answer(outPath, Fail("no type " + args[1])); return; }
            }
            StringBuilder b = new StringBuilder("{\"ok\":true,\"type\":" + Q(t.FullName) + ",\"methods\":[");
            bool first = true;
            foreach (MethodInfo m in t.GetMethods(NmAll))
            {
                if (m.Name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                StringBuilder sig = new StringBuilder();
                sig.Append(m.IsPublic ? "public " : "private ").Append(m.IsStatic ? "static " : "")
                   .Append(m.ReturnType.Name).Append(" ").Append(m.Name).Append("(");
                ParameterInfo[] ps = m.GetParameters();
                for (int i = 0; i < ps.Length; i++)
                    sig.Append(i > 0 ? ", " : "").Append(ps[i].ParameterType.Name).Append(" ").Append(ps[i].Name);
                sig.Append(")");
                b.Append(first ? "" : ",").Append(Q(sig.ToString()));
                first = false;
            }
            b.Append("],\"fields\":[");
            first = true;
            foreach (FieldInfo f in t.GetFields(NmAll))
            {
                if (f.Name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                b.Append(first ? "" : ",").Append(Q(f.FieldType.Name + " " + f.Name));
                first = false;
            }
            Answer(outPath, b.Append("]}").ToString());
        }

        // ---- finding segments by position ----

        static Vector3 NmMid(NetSegment[] segs, NetNode[] nodes, int i)
        {
            Vector3 a = nodes[segs[i].m_startNode].m_position, d = nodes[segs[i].m_endNode].m_position, b, c;
            NetSegment.CalculateMiddlePoints(a, segs[i].m_startDirection, d, segs[i].m_endDirection, true, true, out b, out c);
            return 0.125f * a + 0.375f * b + 0.375f * c + 0.125f * d;
        }

        static long NmKey(int cx, int cz) { return ((long)cx << 32) ^ (uint)cz; }

        // every segment's midpoint, in a grid of NmCell-metre squares
        static Dictionary<long, List<int>> NmIndex(out Vector3[] mids)
        {
            NetManager nm = NetManager.instance;
            NetSegment[] segs = nm.m_segments.m_buffer;
            NetNode[] nodes = nm.m_nodes.m_buffer;
            mids = new Vector3[segs.Length];
            Dictionary<long, List<int>> grid = new Dictionary<long, List<int>>();
            for (int i = 1; i < segs.Length; i++)
            {
                if ((segs[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                Vector3 m = NmMid(segs, nodes, i);
                mids[i] = m;
                long k = NmKey(Mathf.FloorToInt(m.x / NmCell), Mathf.FloorToInt(m.z / NmCell));
                List<int> l;
                if (!grid.TryGetValue(k, out l)) { l = new List<int>(); grid[k] = l; }
                l.Add(i);
            }
            return grid;
        }

        // segments with a midpoint within r of (x, z), nearest first
        static List<KeyValuePair<float, int>> NmNear(Dictionary<long, List<int>> grid, Vector3[] mids, float x, float z, float r)
        {
            List<KeyValuePair<float, int>> found = new List<KeyValuePair<float, int>>();
            int x0 = Mathf.FloorToInt((x - r) / NmCell), x1 = Mathf.FloorToInt((x + r) / NmCell);
            int z0 = Mathf.FloorToInt((z - r) / NmCell), z1 = Mathf.FloorToInt((z + r) / NmCell);
            for (int cx = x0; cx <= x1; cx++)
                for (int cz = z0; cz <= z1; cz++)
                {
                    List<int> l;
                    if (!grid.TryGetValue(NmKey(cx, cz), out l)) continue;
                    foreach (int i in l)
                    {
                        float d = Mathf.Sqrt((mids[i].x - x) * (mids[i].x - x) + (mids[i].z - z) * (mids[i].z - z));
                        if (d <= r) found.Add(new KeyValuePair<float, int>(d, i));
                    }
                }
            found.Sort(delegate(KeyValuePair<float, int> p, KeyValuePair<float, int> q) { return p.Key.CompareTo(q.Key); });
            return found;
        }

        // ---- setting a name ----
        //
        // NetManager.SetSegmentName returns a coroutine for SimulationManager.AddAction, and its
        // work is done by the private SetSegmentNameImpl. These commands already run on the
        // simulation thread, so call the Impl directly when it is there, and otherwise run the
        // coroutine to its end.

        static MethodInfo nmImpl, nmCoroutine, nmGet;
        static bool nmLooked;

        static void NmLook()
        {
            if (nmLooked) return;
            nmLooked = true;
            Type[] sig = new Type[] { typeof(ushort), typeof(string) };
            nmImpl = typeof(NetManager).GetMethod("SetSegmentNameImpl", NmAll, null, sig, null);
            nmCoroutine = typeof(NetManager).GetMethod("SetSegmentName", NmAll, null, sig, null);
            nmGet = typeof(NetManager).GetMethod("GetSegmentName", NmAll, null, new Type[] { typeof(ushort) }, null);
        }

        static bool NmSet(ushort seg, string name)
        {
            NmLook();
            object[] a = new object[] { seg, name };
            if (nmImpl != null)
            {
                object r = nmImpl.Invoke(NetManager.instance, a);
                return !(r is bool) || (bool)r;
            }
            if (nmCoroutine != null)
            {
                object r = nmCoroutine.Invoke(NetManager.instance, a);
                IEnumerator it = r as IEnumerator;
                bool last = true;
                while (it != null && it.MoveNext())
                    if (it.Current is bool) last = (bool)it.Current;
                return last;
            }
            throw new Exception("NetManager has no SetSegmentNameImpl or SetSegmentName(ushort, string)");
        }

        static string NmGet(ushort seg)
        {
            NmLook();
            return nmGet != null ? nmGet.Invoke(NetManager.instance, new object[] { seg }) as string : null;
        }

        // ---- names ----

        // nodes in the same kind of grid as the segment midpoints
        static Dictionary<long, List<int>> NmNodeIndex()
        {
            NetNode[] nodes = NetManager.instance.m_nodes.m_buffer;
            Dictionary<long, List<int>> grid = new Dictionary<long, List<int>>();
            for (int i = 1; i < nodes.Length; i++)
            {
                if ((nodes[i].m_flags & NetNode.Flags.Created) == 0) continue;
                Vector3 m = nodes[i].m_position;
                long k = NmKey(Mathf.FloorToInt(m.x / NmCell), Mathf.FloorToInt(m.z / NmCell));
                List<int> l;
                if (!grid.TryGetValue(k, out l)) { l = new List<int>(); grid[k] = l; }
                l.Add(i);
            }
            return grid;
        }

        static float NmDist(Vector3 p, float x, float z)
        {
            return Mathf.Sqrt((p.x - x) * (p.x - x) + (p.z - z) * (p.z - z));
        }

        // the unused segment whose end nodes lie within r of (x1, z1) and (x2, z2), either way round
        static int NmByEnds(Dictionary<long, List<int>> nodeGrid, Dictionary<int, bool> used,
                            float x1, float z1, float x2, float z2, float r)
        {
            NetNode[] nodes = NetManager.instance.m_nodes.m_buffer;
            NetSegment[] segs = NetManager.instance.m_segments.m_buffer;
            int best = 0;
            float bestD = float.MaxValue;
            int cx0 = Mathf.FloorToInt((x1 - r) / NmCell), cx1 = Mathf.FloorToInt((x1 + r) / NmCell);
            int cz0 = Mathf.FloorToInt((z1 - r) / NmCell), cz1 = Mathf.FloorToInt((z1 + r) / NmCell);
            for (int cx = cx0; cx <= cx1; cx++)
                for (int cz = cz0; cz <= cz1; cz++)
                {
                    List<int> l;
                    if (!nodeGrid.TryGetValue(NmKey(cx, cz), out l)) continue;
                    foreach (int n in l)
                    {
                        float d1 = NmDist(nodes[n].m_position, x1, z1);
                        if (d1 > r) continue;
                        for (int k = 0; k < 8; k++)
                        {
                            ushort s = nodes[n].GetSegment(k);
                            if (s == 0 || used.ContainsKey(s)) continue;
                            ushort other = segs[s].m_startNode == n ? segs[s].m_endNode : segs[s].m_startNode;
                            float d2 = NmDist(nodes[other].m_position, x2, z2);
                            if (d2 <= r && d1 + d2 < bestD) { bestD = d1 + d2; best = s; }
                        }
                    }
                }
            return best;
        }

        static void Cmd_names(string[] args, string[] lines, string outPath)
        {
            float radius = args.Length > 0 ? P(args[0]) : 6f;
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetSegment[] segs = NetManager.instance.m_segments.m_buffer;
                    Vector3[] mids;
                    Dictionary<long, List<int>> grid = NmIndex(out mids);
                    Dictionary<long, List<int>> nodeGrid = NmNodeIndex();
                    Dictionary<int, bool> used = new Dictionary<int, bool>();
                    int named = 0, notFound = 0, failed = 0;
                    List<string> missed = new List<string>();
                    for (int li = 1; li < lines.Length; li++)
                    {
                        string line = lines[li].Trim();
                        if (line.Length == 0) continue;
                        string[] p = line.Split(' ');
                        int hit = 0;
                        string name;
                        if (p[0] == "E" && p.Length >= 6)
                        {
                            name = Rest(p, 5);
                            hit = NmByEnds(nodeGrid, used, P(p[1]), P(p[2]), P(p[3]), P(p[4]), radius);
                        }
                        else if (p[0] == "M" && p.Length >= 4)
                        {
                            name = Rest(p, 3);
                            foreach (KeyValuePair<float, int> c in NmNear(grid, mids, P(p[1]), P(p[2]), radius))
                                if (!used.ContainsKey(c.Value)) { hit = c.Value; break; }
                        }
                        else continue;
                        if (hit == 0)
                        {
                            notFound++;
                            if (missed.Count < 50) missed.Add(line);
                            continue;
                        }
                        used[hit] = true;
                        if (NmSet((ushort)hit, name)) named++;
                        else failed++;
                    }
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"named\":" + named + ",\"notFound\":" + notFound
                        + ",\"failed\":" + failed + ",\"missed\":[");
                    for (int i = 0; i < missed.Count; i++) b.Append(i > 0 ? "," : "").Append(Q(missed[i]));
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // ---- segname: read names back ----

        static void Cmd_segname(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 2) { Answer(outPath, Fail("segname x z [radius]")); return; }
            float x = P(args[0]), z = P(args[1]), r = args.Length > 2 ? P(args[2]) : 10f;
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetSegment[] segs = NetManager.instance.m_segments.m_buffer;
                    Vector3[] mids;
                    Dictionary<long, List<int>> grid = NmIndex(out mids);
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"segments\":[");
                    bool first = true;
                    foreach (KeyValuePair<float, int> c in NmNear(grid, mids, x, z, r))
                    {
                        NetInfo info = segs[c.Value].Info;
                        b.Append(first ? "" : ",").Append("{\"id\":").Append(c.Value)
                         .Append(",\"dist\":").Append(F(c.Key))
                         .Append(",\"mid\":").Append(V(mids[c.Value]))
                         .Append(",\"prefab\":").Append(Q(info != null ? info.name : null))
                         .Append(",\"custom\":").Append((segs[c.Value].m_flags & NetSegment.Flags.CustomName) != 0 ? "true" : "false")
                         .Append(",\"name\":").Append(Q(NmGet((ushort)c.Value))).Append("}");
                        first = false;
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // ---- clearnames: back to the game's own names ----

        static void Cmd_clearnames(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetSegment[] segs = NetManager.instance.m_segments.m_buffer;
                    int n = 0;
                    for (int i = 1; i < segs.Length; i++)
                    {
                        if ((segs[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                        if ((segs[i].m_flags & NetSegment.Flags.CustomName) == 0) continue;
                        NmSet((ushort)i, null);
                        n++;
                    }
                    Answer(outPath, "{\"ok\":true,\"cleared\":" + n + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
