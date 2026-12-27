// Median paths: draws SH1 and SH2's concrete median wall, with a sealed base strip under it,
// along paths that scripts/medians.py works out from the default build's network (pairs of
// one-way motorway pieces). The pieces themselves are not changed, so lone carriageways keep
// their plain look, and the network files stay as they are.
//
//   medians set [dist=N]   followed by one line per bezier piece (game.py medians set sends
//                          "true scale/Wellington medians.json"): store the paths in the map
//                          (they go into the file at the next save, and into a city started
//                          from it) and draw them now
//   medians off            take the paths out of the map and stop drawing
//   medians draw [dist=N]  draw the paths the map carries, without changing them (after a
//                          handlers rebuild, say)
//   medians stop           stop drawing, without changing the map
//   medians status         what the map carries, what is drawn and how many draw calls
//
// A line of "medians set" is 15 numbers and the two pieces beside the median:
//   x0 y0 z0 x1 y1 z1 x2 y2 z2 x3 y3 z3 width crossStart crossEnd|left piece|right piece
// The four points are the median's cubic bezier in game coordinates at the mean height of the
// two carriageways; width is the base strip's width (inner lane edge to inner lane edge, capped
// at 3 m); cross is the right carriageway's height less the left one's (left and right looking
// from the first point to the last) at each end, so the strip slopes from one to the other.
//
// What is saved: one entry in SimulationManager's m_serializableDataStorage
// ("WellingtonBridge.MedianPaths"), as the concrete median's marker is (Handlers_Median.cs). A
// game without our mod keeps it as unknown bytes and shows the plain roads. The bridge's
// OnLevelLoaded calls MedianForLoad (Handlers_Median.cs), which calls MediansForLoad here, so the
// paths are drawn whenever a map or city carrying them loads; OnLevelUnloading stops them.
//
// How it is drawn (from the decompiled NetSegment.RenderInstance, RenderSegments,
// CalculateCorner, CalculateControlMatrix and NetAI's lane placement):
//  - The net shader bends a mesh between two cubic curves: _LeftMatrix and _RightMatrix hold the
//    left and right edges' four control points (columns, relative to the draw position) and a
//    texture length in the fourth row (CalculateControlMatrix, vScale 0.05 as NetAI.GetVScale).
//    _MeshScale is (0.5 / halfWidth, 1 / segmentLength, 1, 1): mesh x from -halfWidth (left
//    edge) to +halfWidth (right edge), mesh z from -L/2 (start) to +L/2 (end), mesh y up from the
//    curve. Left is left looking from the start, as CalculateCorner offsets by
//    Cross(direction, up) and NetAI places a lane at m_position / (2 halfWidth) + 0.5 from it.
//  - Each piece's edges are our own bezier offset by +-half the strip width (the end tangents'
//    normals), raised to each carriageway's own surface height and sloped by cross. One mesh per
//    strip width (to 0.1 m) holds the strip, 2 cm over the carriageway, and the barrier on it.
//  - The material is a copy of the "Highway Elevated" segment material that the concrete median
//    uses (Handlers_Median.cs MdDonor, MdSegmentMaterial): the barrier's texture coordinates are
//    the box of that mesh's parapet vertices, and the strip's are one point of its deck asphalt
//    (MdAsphalt at the middle of its middle lane). It needs no surface or height maps.
//  - _ObjectIndex is the colour map place of the nearest carriageway segment (as RenderInstance
//    sets m_dataVector3), _Color the donor's colour with alpha 0 and _ObjectColor black (NetAI).
//  - A MonoBehaviour on a GameObject "WellingtonMedians" calls Graphics.DrawMesh every frame for
//    the pieces within dist metres (default 2000) of the camera, in the donor's layer, with a
//    generous mesh box (128 x 24 x 128 m round the piece's middle) so Unity's own frustum
//    culling does the rest. Nothing is drawn when the camera's layer mask leaves the layer out
//    (the underground view). One draw call per piece in reach.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const string MdsDataId = "WellingtonBridge.MedianPaths";
        const string MdsObjectName = "WellingtonMedians";
        const float MdsSegLength = 64f;      // the nominal length the mesh is made for
        const float MdsLift = 0.12f;         // the strip and the barrier's foot over the carriageway (m)
        const float MdsDefaultDist = 2000f;  // draw pieces within this far of the camera (m)

        class MdsPiece
        {
            public Vector3 a, b, c, d;
            public float width, crossA, crossB;
            public string left, right;
        }

        // ---- the saved paths: "WBMP", format 1, a count, then per piece 15 floats and two names ----

        static byte[] MdsBytes(List<MdsPiece> ps)
        {
            MemoryStream ms = new MemoryStream();
            BinaryWriter w = new BinaryWriter(ms, Encoding.UTF8);
            w.Write(new byte[] { (byte)'W', (byte)'B', (byte)'M', (byte)'P', 1 });
            w.Write(ps.Count);
            foreach (MdsPiece p in ps)
            {
                foreach (Vector3 v in new Vector3[] { p.a, p.b, p.c, p.d }) { w.Write(v.x); w.Write(v.y); w.Write(v.z); }
                w.Write(p.width); w.Write(p.crossA); w.Write(p.crossB);
                w.Write(p.left ?? ""); w.Write(p.right ?? "");
            }
            w.Flush();
            return ms.ToArray();
        }

        static List<MdsPiece> MdsParse(byte[] d, out string problem)
        {
            problem = null;
            List<MdsPiece> ps = new List<MdsPiece>();
            if (d.Length < 9 || d[0] != 'W' || d[1] != 'B' || d[2] != 'M' || d[3] != 'P') { problem = "not median paths"; return ps; }
            if (d[4] != 1) { problem = "median paths format " + d[4] + ", this reads format 1"; return ps; }
            try
            {
                BinaryReader r = new BinaryReader(new MemoryStream(d, 5, d.Length - 5), Encoding.UTF8);
                int n = r.ReadInt32();
                for (int i = 0; i < n; i++)
                {
                    MdsPiece p = new MdsPiece();
                    p.a = new Vector3(r.ReadSingle(), r.ReadSingle(), r.ReadSingle());
                    p.b = new Vector3(r.ReadSingle(), r.ReadSingle(), r.ReadSingle());
                    p.c = new Vector3(r.ReadSingle(), r.ReadSingle(), r.ReadSingle());
                    p.d = new Vector3(r.ReadSingle(), r.ReadSingle(), r.ReadSingle());
                    p.width = r.ReadSingle(); p.crossA = r.ReadSingle(); p.crossB = r.ReadSingle();
                    p.left = r.ReadString(); p.right = r.ReadString();
                    ps.Add(p);
                }
            }
            catch (Exception e) { problem = "median paths cut short: " + e.Message; }
            return ps;
        }

        // one line of "medians set"
        static MdsPiece MdsLine(string line)
        {
            string[] parts = line.Split('|');
            string[] f = parts[0].Split(new char[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
            if (f.Length != 15) throw new FormatException("a median piece needs 15 numbers: " + line);
            float[] v = new float[15];
            for (int i = 0; i < 15; i++) v[i] = P(f[i]);
            MdsPiece p = new MdsPiece();
            p.a = new Vector3(v[0], v[1], v[2]); p.b = new Vector3(v[3], v[4], v[5]);
            p.c = new Vector3(v[6], v[7], v[8]); p.d = new Vector3(v[9], v[10], v[11]);
            p.width = v[12]; p.crossA = v[13]; p.crossB = v[14];
            p.left = parts.Length > 1 ? parts[1].Trim() : "";
            p.right = parts.Length > 2 ? parts[2].Trim() : "";
            return p;
        }

        // ---- the bridge's calls, through MedianForLoad and MedianForUnload ----

        public static string MediansForLoad()
        {
            StringBuilder b = new StringBuilder("{");
            MdsStop();
            byte[] d = MdFileMode() ? MdReadData(MdsDataId) : null;
            if (!MdFileMode()) b.Append("\"drawn\":false,\"reason\":\"this mode loads no map or city file\"");
            else if (d == null) b.Append("\"drawn\":false,\"reason\":\"the map carries no median paths\"");
            else
            {
                string problem;
                List<MdsPiece> ps = MdsParse(d, out problem);
                if (problem != null) b.Append("\"problem\":").Append(Q(problem)).Append(",");
                b.Append("\"drawn\":true,").Append(MdsStart(ps, MdsDefaultDist));
            }
            return b.Append("}").ToString();
        }

        public static string MediansForUnload()
        {
            return "{\"stopped\":" + MdsStop() + "}";
        }

        // ---- the command ----

        public static void Cmd_medians(string[] args, string[] lines, string outPath)
        {
            try
            {
                string sub = args.Length > 0 ? args[0] : "status";
                float dist = MdsDefaultDist;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i].StartsWith("dist=")) dist = Mathf.Clamp(P(args[i].Substring(5)), 100f, 20000f);
                    else { Answer(outPath, Fail("unknown setting " + args[i])); return; }
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"command\":").Append(Q(sub));
                switch (sub)
                {
                    case "set":
                    {
                        List<MdsPiece> ps = new List<MdsPiece>();
                        for (int i = 1; i < lines.Length; i++)
                            if (lines[i].Trim().Length > 0) ps.Add(MdsLine(lines[i]));
                        if (ps.Count == 0) { Answer(outPath, Fail("medians set needs the pieces, one a line (game.py medians set FILE)")); return; }
                        byte[] d = MdsBytes(ps);
                        MdWriteData(MdsDataId, d);
                        b.Append(",\"stored\":").Append(ps.Count).Append(",\"bytes\":").Append(d.Length).Append(",");
                        b.Append(MdsStart(ps, dist));
                        break;
                    }
                    case "draw":
                    {
                        byte[] d = MdReadData(MdsDataId);
                        if (d == null) { Answer(outPath, Fail("the map carries no median paths; send them with medians set")); return; }
                        string problem;
                        List<MdsPiece> ps = MdsParse(d, out problem);
                        if (problem != null) b.Append(",\"problem\":").Append(Q(problem));
                        b.Append(",").Append(MdsStart(ps, dist));
                        break;
                    }
                    case "off":
                        MdWriteData(MdsDataId, null);
                        b.Append(",\"stopped\":").Append(MdsStop());
                        break;
                    case "stop":
                        b.Append(",\"stopped\":").Append(MdsStop());
                        break;
                    case "status":
                    {
                        byte[] d = MdReadData(MdsDataId);
                        b.Append(",\"stored\":");
                        if (d == null) b.Append("null");
                        else
                        {
                            string problem;
                            List<MdsPiece> ps = MdsParse(d, out problem);
                            float len = 0f;
                            foreach (MdsPiece p in ps) len += MdsLength(p);
                            b.Append("{\"pieces\":").Append(ps.Count).Append(",\"bytes\":").Append(d.Length)
                             .Append(",\"km\":").Append(F(len / 1000f)).Append(",\"problem\":").Append(Q(problem)).Append("}");
                        }
                        b.Append(",\"fileMode\":").Append(MdFileMode() ? "true" : "false");
                        b.Append(",\"bridgeHasLoader\":").Append(MdBridgeHasLoader() ? "true" : "false");
                        object last = AppDomain.CurrentDomain.GetData(MdLoadKey);
                        b.Append(",\"lastLoad\":").Append(last as string ?? "null");
                        b.Append(",\"drawers\":[");
                        bool first = true;
                        foreach (MonoBehaviour mb in MdsDrawers())
                        {
                            if (!first) b.Append(",");
                            first = false;
                            b.Append("{\"assembly\":").Append(Q(mb.GetType().Assembly.GetName().Name));
                            foreach (string f in new string[] { "pieces", "drawnLastFrame", "drawnMost", "maxDist", "layer", "note" })
                            {
                                FieldInfo fi = mb.GetType().GetField(f);
                                object v = fi != null ? fi.GetValue(mb) : null;
                                b.Append(",").Append(Q(f)).Append(":");
                                if (v == null) b.Append("null");
                                else if (v is string) b.Append(Q((string)v));
                                else if (v is float) b.Append(F((float)v));
                                else b.Append(v.ToString());
                            }
                            b.Append("}");
                        }
                        b.Append("]");
                        break;
                    }
                    default:
                        Answer(outPath, Fail("medians set|off|draw|stop|status [dist=N]"));
                        return;
                }
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        static float MdsLength(MdsPiece p)
        {
            float L = 0f;
            Vector3 last = p.a;
            for (int i = 1; i <= 16; i++)
            {
                Vector3 q = MdsBez(p, i / 16f);
                L += Vector3.Distance(last, q);
                last = q;
            }
            return L;
        }

        static Vector3 MdsBez(MdsPiece p, float t)
        {
            float u = 1f - t;
            return u * u * u * p.a + 3f * u * u * t * p.b + 3f * u * t * t * p.c + t * t * t * p.d;
        }

        // ---- starting and stopping the drawer ----

        // every drawer, from this copy of the library or an older one
        static List<MonoBehaviour> MdsDrawers()
        {
            List<MonoBehaviour> l = new List<MonoBehaviour>();
            foreach (MonoBehaviour mb in UnityEngine.Object.FindObjectsOfType(typeof(MonoBehaviour)))
                if (mb != null && mb.GetType().Name == "MdsDrawer") l.Add(mb);
            return l;
        }

        // Stops every drawer (its OnDestroy frees its meshes and material). Returns how many.
        static int MdsStop()
        {
            int n = 0;
            foreach (MonoBehaviour mb in MdsDrawers())
            {
                // stop it drawing this frame too, whatever copy of the library it comes from
                mb.enabled = false;
                UnityEngine.Object.Destroy(mb.gameObject);
                n++;
            }
            return n;
        }

        // Makes the meshes, matrices and material for the pieces and starts a drawer. Returns JSON
        // members (no braces) describing what was made.
        static string MdsStart(List<MdsPiece> ps, float dist)
        {
            int stopped = MdsStop();
            StringBuilder b = new StringBuilder("\"stoppedFirst\":").Append(stopped);
            Rect box;
            int parapet;
            string note;
            NetInfo.Segment donor = MdDonor(out box, out parapet, out note);
            if (donor == null || donor.m_material == null)
                return b.Append(",\"drawing\":false,\"note\":").Append(Q(note ?? "no donor material")).ToString();
            if (parapet == 0) box = new Rect(0.5f, 0.5f, 0f, 0f);

            // the asphalt point on the donor's deck: the middle of its middle lane
            Vector2 asphalt = box.center;
            string asphaltNote = "asphalt not found on the donor mesh; the strip takes the barrier's colour";
            MdMesh dm = MdRead(donor.m_mesh);
            if (dm != null)
            {
                float sy = MdSurfaceY(dm, 0f);
                Vector2 uv;
                int sample;
                if (!float.IsNaN(sy) && MdAsphalt(dm, 0f, sy, out uv, out sample)) { asphalt = uv; asphaltNote = null; }
            }

            GameObject go = new GameObject(MdsObjectName);
            MdsDrawer dr = go.AddComponent<MdsDrawer>();
            dr.maxDist = dist;
            dr.layer = donor.m_layer;
            dr.material = MdSegmentMaterial(donor.m_material);
            dr.made.Add(dr.material);
            NetInfo donorInfo = PrefabCollection<NetInfo>.FindLoaded(MdDonorName);
            Color col = donorInfo != null ? donorInfo.m_color : Color.grey;
            col.a = 0f;
            dr.color = col;

            NetManager nm = NetManager.instance;
            dr.idLeft = nm.ID_LeftMatrix; dr.idRight = nm.ID_RightMatrix; dr.idMeshScale = nm.ID_MeshScale;
            dr.idObjectIndex = nm.ID_ObjectIndex; dr.idColor = nm.ID_Color; dr.idObjectColor = nm.ID_ObjectColor;

            Dictionary<string, float> surface = new Dictionary<string, float>();
            Dictionary<int, Mesh> meshes = new Dictionary<int, Mesh>();
            MdSettings st = new MdSettings();   // the barrier: 0.8 m wide, 0.81 m high, both faces drawn
            List<ushort> near = MdsMotorwaySegments();
            int n = ps.Count;
            dr.pos = new Vector3[n]; dr.left = new Matrix4x4[n]; dr.right = new Matrix4x4[n];
            dr.scale = new Vector4[n]; dr.objectIndex = new Vector4[n]; dr.mesh = new Mesh[n];
            for (int i = 0; i < n; i++)
            {
                MdsPiece p = ps[i];
                int key = Mathf.Clamp(Mathf.RoundToInt(p.width * 5f), 5, 20);   // half width in tenths of a metre
                float W = key / 10f;
                Mesh m;
                if (!meshes.TryGetValue(key, out m))
                {
                    m = MdsMesh(W, box, asphalt, st);
                    meshes[key] = m;
                    dr.made.Add(m);
                }
                float sl = MdsSurface(p.left, surface), sr = MdsSurface(p.right, surface);
                Vector3 tA = MdsFlat(p.b - p.a, p.d - p.a), tD = MdsFlat(p.d - p.c, p.d - p.a);
                Vector3 nA = new Vector3(-tA.z, 0f, tA.x) * W, nD = new Vector3(-tD.z, 0f, tD.x) * W;
                Vector3 upLA = Vector3.up * (sl - p.crossA * 0.5f), upRA = Vector3.up * (sr + p.crossA * 0.5f);
                Vector3 upLD = Vector3.up * (sl - p.crossB * 0.5f), upRD = Vector3.up * (sr + p.crossB * 0.5f);
                Vector3 la = p.a + nA + upLA, lb = p.b + nA + upLA, lc = p.c + nD + upLD, ld = p.d + nD + upLD;
                Vector3 ra = p.a - nA + upRA, rb = p.b - nA + upRA, rc = p.c - nD + upRD, rd = p.d - nD + upRD;
                Vector3 pos = (p.a + p.d) * 0.5f;
                dr.pos[i] = pos;
                dr.left[i] = NetSegment.CalculateControlMatrix(la, lb, lc, ld, ra, rb, rc, rd, pos, 0.05f);
                dr.right[i] = NetSegment.CalculateControlMatrix(ra, rb, rc, rd, la, lb, lc, ld, pos, 0.05f);
                dr.scale[i] = new Vector4(0.5f / W, 1f / MdsSegLength, 1f, 1f);
                dr.mesh[i] = m;
                ushort seg = MdsNearest(near, MdsBez(p, 0.5f));
                Vector4 loc = seg != 0 ? RenderManager.GetColorLocation((uint)(49152 + seg)) : Vector4.zero;
                dr.objectIndex[i] = new Vector4(loc.x, loc.y, loc.x, loc.y);
            }
            dr.pieces = n;
            dr.note = (note != null ? note + "; " : "") + (asphaltNote ?? "");
            if (dr.note.Length == 0) dr.note = null;

            b.Append(",\"drawing\":true,\"pieces\":").Append(n).Append(",\"meshes\":").Append(meshes.Count)
             .Append(",\"maxDist\":").Append(F(dist)).Append(",\"layer\":").Append(dr.layer)
             .Append(",\"donorUv\":[").Append(F(box.xMin)).Append(",").Append(F(box.yMin)).Append(",").Append(F(box.xMax)).Append(",").Append(F(box.yMax)).Append("]")
             .Append(",\"parapetVertices\":").Append(parapet)
             .Append(",\"asphaltUv\":[").Append(F(asphalt.x)).Append(",").Append(F(asphalt.y)).Append("]")
             .Append(",\"note\":").Append(Q(dr.note))
             .Append(",\"surfaces\":{");
            bool first = true;
            foreach (KeyValuePair<string, float> kv in surface)
            {
                if (!first) b.Append(",");
                first = false;
                b.Append(Q(kv.Key)).Append(":").Append(F(kv.Value));
            }
            return b.Append("}").ToString();
        }

        static Vector3 MdsFlat(Vector3 v, Vector3 fallback)
        {
            v.y = 0f;
            if (v.sqrMagnitude < 1e-6f) { v = fallback; v.y = 0f; }
            if (v.sqrMagnitude < 1e-6f) v = Vector3.forward;
            return v.normalized;
        }

        // The height of a piece's carriageway over its curve: the middle value of the upward
        // vertices 0.3 to 2 m from its centre line in its road-layer segment meshes (MdSurfaceY),
        // or 0 when the piece isn't loaded or its meshes can't be read.
        static float MdsSurface(string prefab, Dictionary<string, float> cache)
        {
            if (string.IsNullOrEmpty(prefab)) return 0f;
            float y;
            if (cache.TryGetValue(prefab, out y)) return y;
            y = 0f;
            NetInfo info = PrefabCollection<NetInfo>.FindLoaded(prefab);
            if (info != null && info.m_segments != null)
                foreach (NetInfo.Segment s in info.m_segments)
                {
                    if (s.m_layer != info.m_prefabDataLayer) continue;
                    MdMesh d = MdRead(s.m_mesh);
                    if (d == null) continue;
                    float sy = MdSurfaceY(d, 0f);
                    if (!float.IsNaN(sy)) { y = sy; break; }
                }
            cache[prefab] = y;
            return y;
        }

        // The motorway segments in the game now (the one-way highway pieces), for the colour map.
        static List<ushort> MdsMotorwaySegments()
        {
            List<ushort> l = new List<ushort>();
            NetManager nm = NetManager.instance;
            for (uint i = 1; i < nm.m_segments.m_size; i++)
            {
                if ((nm.m_segments.m_buffer[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                NetInfo info = nm.m_segments.m_buffer[i].Info;
                if (info == null || info.m_class == null || info.m_class.name != "Highway") continue;
                l.Add((ushort)i);
            }
            return l;
        }

        static ushort MdsNearest(List<ushort> segs, Vector3 p)
        {
            NetManager nm = NetManager.instance;
            ushort best = 0;
            float bd = 60f * 60f;
            foreach (ushort s in segs)
            {
                Vector3 m = nm.m_segments.m_buffer[s].m_middlePosition;
                float dx = m.x - p.x, dz = m.z - p.z, dd = dx * dx + dz * dz;
                if (dd < bd) { bd = dd; best = s; }
            }
            return best;
        }

        // The mesh for a strip half width W: the barrier (MdBarrierMesh, its foot at MdsLift) and a
        // flat strip from -W to W at MdsLift, textured at the asphalt point, both 64 m long in 16
        // steps and with both windings, so they show whichever way the shader turns them.
        static Mesh MdsMesh(float W, Rect box, Vector2 asphalt, MdSettings st)
        {
            Mesh bar = MdBarrierMesh(MdsSegLength, MdsLift, box, st);
            List<Vector3> v = new List<Vector3>(bar.vertices);
            List<Vector3> n = new List<Vector3>(bar.normals);
            List<Vector4> tg = new List<Vector4>(bar.tangents);
            List<Vector2> uv = new List<Vector2>(bar.uv);
            List<int> t = new List<int>(bar.triangles);
            UnityEngine.Object.Destroy(bar);
            int b0 = v.Count;
            for (int k = 0; k < MdRings; k++)
            {
                float z = -MdsSegLength * 0.5f + MdsSegLength * k / (MdRings - 1f);
                v.Add(new Vector3(-W, MdsLift, z)); v.Add(new Vector3(W, MdsLift, z));
                n.Add(Vector3.up); n.Add(Vector3.up);
                tg.Add(new Vector4(1f, 0f, 0f, 1f)); tg.Add(new Vector4(1f, 0f, 0f, 1f));
                uv.Add(asphalt); uv.Add(asphalt);
            }
            for (int k = 0; k + 1 < MdRings; k++)
            {
                int a = b0 + 2 * k, bb = a + 1, c = a + 3, e = a + 2;
                MdTri(t, a, c, bb, 2);
                MdTri(t, a, e, c, 2);
            }
            Mesh m = new Mesh();
            m.name = MdTag + " median path " + F(W);
            m.vertices = v.ToArray();
            m.normals = n.ToArray();
            m.tangents = tg.ToArray();
            m.uv = uv.ToArray();
            Color32[] c32 = new Color32[v.Count];
            for (int i = 0; i < c32.Length; i++) c32[i] = new Color32(255, 255, 255, 255);
            m.colors32 = c32;
            m.triangles = t.ToArray();
            // the shader moves the vertices onto the curves, relative to the draw position; the box
            // is what Unity culls by, so it must hold any piece (at most about 64 m long)
            m.bounds = new Bounds(Vector3.zero, new Vector3(128f, 24f, 128f));
            return m;
        }
    }

    // Draws the median pieces every frame. Its fields are public so "medians status" can read
    // them by name from any copy of the library.
    public class MdsDrawer : MonoBehaviour
    {
        public Vector3[] pos;
        public Matrix4x4[] left, right;
        public Vector4[] scale, objectIndex;
        public Mesh[] mesh;
        public Material material;
        public Color color;
        public int layer;
        public float maxDist = 2000f;
        public int pieces, drawnLastFrame, drawnMost;
        public string note;
        public int idLeft, idRight, idMeshScale, idObjectIndex, idColor, idObjectColor;
        public List<UnityEngine.Object> made = new List<UnityEngine.Object>();
        MaterialPropertyBlock block;

        void Update()
        {
            drawnLastFrame = 0;
            if (pos == null || material == null) return;
            Vector3 cam;
            int mask = -1;
            RenderManager.CameraInfo ci = Singleton<RenderManager>.exists ? Singleton<RenderManager>.instance.CurrentCameraInfo : null;
            if (ci != null) { cam = ci.m_position; mask = ci.m_layerMask; }
            else if (Camera.main != null) cam = Camera.main.transform.position;
            else return;
            if ((mask & (1 << layer)) == 0) return;
            if (block == null) block = new MaterialPropertyBlock();
            float d2 = maxDist * maxDist;
            for (int i = 0; i < pos.Length; i++)
            {
                if ((pos[i] - cam).sqrMagnitude > d2) continue;
                block.Clear();
                block.SetMatrix(idLeft, left[i]);
                block.SetMatrix(idRight, right[i]);
                block.SetVector(idMeshScale, scale[i]);
                block.SetVector(idObjectIndex, objectIndex[i]);
                block.SetColor(idColor, color);
                block.SetColor(idObjectColor, Color.black);
                Graphics.DrawMesh(mesh[i], pos[i], Quaternion.identity, material, layer, null, 0, block);
                drawnLastFrame++;
            }
            if (drawnLastFrame > drawnMost) drawnMost = drawnLastFrame;
        }

        void OnDestroy()
        {
            foreach (UnityEngine.Object o in made)
                if (o != null) Destroy(o);
            made.Clear();
        }
    }
}
