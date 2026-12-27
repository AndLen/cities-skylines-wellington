// traffic [N]
//     The city's traffic flow (VehicleManager.m_lastTrafficFlow, the Traffic info view's percentage),
//     how many road segments are at each traffic density (NetSegment.m_trafficDensity, 0 to 100, the
//     colour the info view draws), and the N densest segments (default 30) with their street name,
//     piece and middle.
using System;
using System.Collections.Generic;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_traffic(string[] args, string[] lines, string outPath)
        {
            int top = 30;
            if (args.Length > 0) int.TryParse(args[0], out top);
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    NetSegment[] segs = nm.m_segments.m_buffer;
                    int[] bands = new int[5];   // 0-19, 20-39, 40-59, 60-79, 80-100
                    int roads = 0;
                    List<KeyValuePair<int, ushort>> dense = new List<KeyValuePair<int, ushort>>();
                    for (int i = 1; i < segs.Length; i++)
                    {
                        if ((segs[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                        NetInfo info = segs[i].Info;
                        if (info == null || info.m_class.m_service != ItemClass.Service.Road) continue;
                        roads++;
                        int d = segs[i].m_trafficDensity;
                        bands[Math.Min(4, d / 20)]++;
                        if (d >= 60) dense.Add(new KeyValuePair<int, ushort>(d, (ushort)i));
                    }
                    dense.Sort((a, b) => b.Key.CompareTo(a.Key));
                    StringBuilder b2 = new StringBuilder("{\"ok\":true");
                    b2.Append(",\"flow\":" + VehicleManager.instance.m_lastTrafficFlow);
                    b2.Append(",\"roadSegments\":" + roads);
                    b2.Append(",\"density\":{\"0-19\":" + bands[0] + ",\"20-39\":" + bands[1] + ",\"40-59\":" + bands[2] + ",\"60-79\":" + bands[3] + ",\"80-100\":" + bands[4] + "}");
                    b2.Append(",\"densest\":[");
                    for (int k = 0; k < Math.Min(top, dense.Count); k++)
                    {
                        ushort s = dense[k].Value;
                        Vector3 m = segs[s].m_middlePosition;
                        if (k > 0) b2.Append(",");
                        b2.Append("{\"segment\":" + s + ",\"density\":" + dense[k].Key + ",\"name\":" + Q(nm.GetSegmentName(s))
                            + ",\"piece\":" + Q(segs[s].Info.name) + ",\"x\":" + Mathf.RoundToInt(m.x) + ",\"z\":" + Mathf.RoundToInt(m.z) + "}");
                    }
                    Answer(outPath, b2.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
