// vehiclesnear X Z [R]
//     The vehicles (leaders only) within R metres (default 150) of x z: id, prefab, AI, speed, the
//     segment and lane index their path is on now (PathUnit position at m_pathPositionIndex) with
//     that lane's sideways position, and the source and target buildings' prefab names and
//     positions. For seeing which lane a queue is in and where its vehicles are going.
using System;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_vehiclesnear(string[] args, string[] lines, string outPath)
        {
            float x, z, r = 150f;
            if (args.Length < 2 || !float.TryParse(args[0], out x) || !float.TryParse(args[1], out z))
            { Answer(outPath, Fail("vehiclesnear takes x z [radius]")); return; }
            if (args.Length > 2) float.TryParse(args[2], out r);
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Vehicle[] vs = VehicleManager.instance.m_vehicles.m_buffer;
                    PathManager pm = PathManager.instance;
                    NetManager nm = NetManager.instance;
                    Building[] bs = BuildingManager.instance.m_buildings.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"vehicles\":[");
                    bool first = true;
                    for (int i = 1; i < vs.Length; i++)
                    {
                        if ((vs[i].m_flags & Vehicle.Flags.Created) == 0 || vs[i].m_leadingVehicle != 0 || vs[i].Info == null) continue;
                        Vector3 p = vs[i].GetLastFramePosition();
                        if ((p.x - x) * (p.x - x) + (p.z - z) * (p.z - z) > r * r) continue;
                        string seg = "null";
                        if (vs[i].m_path != 0)
                        {
                            PathUnit.Position pos;
                            if (pm.m_pathUnits.m_buffer[vs[i].m_path].GetPosition(vs[i].m_pathPositionIndex >> 1, out pos))
                            {
                                NetInfo ni = nm.m_segments.m_buffer[pos.m_segment].Info;
                                float side = (ni != null && ni.m_lanes != null && pos.m_lane < ni.m_lanes.Length) ? ni.m_lanes[pos.m_lane].m_position : 0f;
                                string dir = (ni != null && ni.m_lanes != null && pos.m_lane < ni.m_lanes.Length) ? ni.m_lanes[pos.m_lane].m_direction.ToString() : "";
                                bool inv = (nm.m_segments.m_buffer[pos.m_segment].m_flags & NetSegment.Flags.Invert) != 0;
                                seg = "{\"segment\":" + pos.m_segment + ",\"lane\":" + pos.m_lane + ",\"side\":" + side.ToString("0.0")
                                    + ",\"dir\":" + Q(dir) + ",\"invert\":" + (inv ? "true" : "false") + ",\"piece\":" + Q(ni != null ? ni.name : null) + "}";
                            }
                        }
                        ushort src = vs[i].m_sourceBuilding, tgt = vs[i].m_targetBuilding;
                        string bt = (vs[i].m_flags & Vehicle.Flags.TransferToTarget) != 0 ? "toTarget" : ((vs[i].m_flags & Vehicle.Flags.TransferToSource) != 0 ? "toSource" : "");
                        if (!first) b.Append(",");
                        first = false;
                        b.Append("{\"id\":" + i + ",\"prefab\":" + Q(vs[i].Info.name) + ",\"ai\":" + Q(vs[i].Info.m_vehicleAI.GetType().Name)
                            + ",\"x\":" + Mathf.RoundToInt(p.x) + ",\"z\":" + Mathf.RoundToInt(p.z)
                            + ",\"speed\":" + vs[i].GetLastFrameVelocity().magnitude.ToString("0.0")
                            + ",\"path\":" + seg + ",\"transfer\":" + Q(bt)
                            + ",\"source\":" + BuildingRef(bs, src) + ",\"target\":" + BuildingRef(bs, tgt) + "}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        static string BuildingRef(Building[] bs, ushort id)
        {
            if (id == 0 || bs[id].Info == null) return "null";
            return "{\"id\":" + id + ",\"name\":" + Q(bs[id].Info.name) + ",\"x\":" + Mathf.RoundToInt(bs[id].m_position.x) + ",\"z\":" + Mathf.RoundToInt(bs[id].m_position.z) + "}";
        }
    }
}
