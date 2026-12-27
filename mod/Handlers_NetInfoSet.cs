// netinfoset SEGMENT PREFAB [flip]
//     (flip: remake it with its ends swapped, for an asymmetric piece whose wide side faces the
//     wrong way; the Invert flag stays, so traffic keeps left. A custom street name is kept.)
//     Gives a segment and both its end nodes another net prefab in place (NetSegment.Info and
//     NetNode.Info), then updates them, and for an end node with the Outside flag and no building,
//     makes the connection building (ForceOutsideBuilding). With the same number of lanes the
//     segment keeps its lanes; otherwise it is released and made again between the same nodes,
//     with the same directions and Invert flag. Used on 13 December to turn the map-edge pieces of the
//     airplane and ship paths from "Airplane Path" and "Ship Path" into "Airplane Connection Path"
//     and "Ship Connection Path", whose AI brings the outside connection building.
using System;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_netinfoset(string[] args, string[] lines, string outPath)
        {
            ushort seg;
            if (args.Length < 2 || !ushort.TryParse(args[0], out seg)) { Answer(outPath, Fail("netinfoset takes a segment id and a prefab name")); return; }
            bool flip = args[args.Length - 1] == "flip";
            string name = string.Join(" ", args, 1, args.Length - 1 - (flip ? 1 : 0));
            NetInfo info = PrefabCollection<NetInfo>.FindLoaded(name);
            if (info == null) { Answer(outPath, Fail("no net prefab " + name)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    if ((nm.m_segments.m_buffer[seg].m_flags & NetSegment.Flags.Created) == 0) { Answer(outPath, Fail("no segment " + seg)); return; }
                    NetInfo old = nm.m_segments.m_buffer[seg].Info;
                    ushort[] ends = { nm.m_segments.m_buffer[seg].m_startNode, nm.m_segments.m_buffer[seg].m_endNode };
                    if (old.m_lanes.Length == info.m_lanes.Length && !flip)
                        nm.m_segments.m_buffer[seg].Info = info;
                    else
                    {
                        // other lanes: remake the segment between the same nodes, same directions
                        Vector3 sd = nm.m_segments.m_buffer[seg].m_startDirection, ed = nm.m_segments.m_buffer[seg].m_endDirection;
                        bool inv = (nm.m_segments.m_buffer[seg].m_flags & NetSegment.Flags.Invert) != 0;
                        string street = (nm.m_segments.m_buffer[seg].m_flags & NetSegment.Flags.CustomName) != 0 ? nm.GetSegmentName(seg) : null;
                        SimulationManager sm = SimulationManager.instance;
                        nm.ReleaseSegment(seg, true);
                        foreach (ushort n in ends)
                            if ((nm.m_nodes.m_buffer[n].m_flags & NetNode.Flags.Outside) != 0) nm.m_nodes.m_buffer[n].Info = info;
                        ushort ns;
                        bool made = flip ? nm.CreateSegment(out ns, ref sm.m_randomizer, info, ends[1], ends[0], ed, sd, sm.m_currentBuildIndex, sm.m_currentBuildIndex, inv)
                                         : nm.CreateSegment(out ns, ref sm.m_randomizer, info, ends[0], ends[1], sd, ed, sm.m_currentBuildIndex, sm.m_currentBuildIndex, inv);
                        if (!made)
                        { Answer(outPath, Fail("segment " + seg + " released but the new one was not created")); return; }
                        sm.m_currentBuildIndex++;
                        if (street != null)
                        {
                            System.Collections.Generic.IEnumerator<bool> rn = nm.SetSegmentName(ns, street);
                            while (rn.MoveNext()) { }
                        }
                        seg = ns;
                    }
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"segment\":" + seg + ",\"was\":" + Q(old.name) + ",\"now\":" + Q(info.name) + ",\"nodes\":[");
                    for (int k = 0; k < 2; k++)
                    {
                        ushort n = ends[k];
                        bool outside = (nm.m_nodes.m_buffer[n].m_flags & NetNode.Flags.Outside) != 0;
                        if (outside) nm.m_nodes.m_buffer[n].Info = info;
                        nm.UpdateNode(n);
                        bool made = outside && ForceOutsideBuilding(n);
                        if (k > 0) b.Append(",");
                        b.Append("{\"node\":" + n + ",\"outside\":" + (outside ? "true" : "false") + ",\"made\":" + (made ? "true" : "false") + ",\"building\":" + nm.m_nodes.m_buffer[n].m_building + "}");
                    }
                    nm.UpdateSegment(seg);
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
