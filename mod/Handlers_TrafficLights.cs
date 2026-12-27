// trafficlights on|off NODE [NODE ...]
//     Turns a junction's traffic lights on or off as the game's own junction button does
//     (RoadBaseAI.ClickNodeButton): sets or clears TrafficLights, marks CustomTrafficLights, and has
//     the road's AI update the node's flags, which drops the change if the junction can't have
//     lights (CanEnableTrafficLights). Reports each node's lights after. Added on 13 December 2026
//     when the user asked for traffic lights to be set by script, from OpenStreetMap's signals.
using System;
using System.Collections.Generic;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_trafficlights(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 2 || (args[0] != "on" && args[0] != "off")) { Answer(outPath, Fail("trafficlights takes on|off and node ids")); return; }
            bool on = args[0] == "on";
            List<ushort> ids = new List<ushort>();
            for (int i = 1; i < args.Length; i++) { ushort v; if (ushort.TryParse(args[i], out v)) ids.Add(v); }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetNode[] nodes = NetManager.instance.m_nodes.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":[");
                    int changed = 0, refused = 0;
                    for (int k = 0; k < ids.Count; k++)
                    {
                        ushort id = ids[k];
                        string state;
                        if ((nodes[id].m_flags & NetNode.Flags.Created) == 0 || (nodes[id].m_flags & NetNode.Flags.Junction) == 0 || nodes[id].Info == null)
                            state = "not a junction";
                        else
                        {
                            bool had = (nodes[id].m_flags & NetNode.Flags.TrafficLights) != 0;
                            if (had != on)
                            {
                                if (on) nodes[id].m_flags |= NetNode.Flags.TrafficLights;
                                else nodes[id].m_flags &= ~NetNode.Flags.TrafficLights;
                                nodes[id].m_flags |= NetNode.Flags.CustomTrafficLights;
                                nodes[id].Info.m_netAI.UpdateNodeFlags(id, ref nodes[id]);
                                NetManager.instance.UpdateNodeRenderer(id, true);
                            }
                            bool has = (nodes[id].m_flags & NetNode.Flags.TrafficLights) != 0;
                            state = has == on ? (had == on ? "already" : "changed") : "refused";
                            if (state == "changed") changed++;
                            if (state == "refused") refused++;
                        }
                        b.Append((k > 0 ? "," : "") + "[" + id + "," + Q(state) + "]");
                    }
                    Answer(outPath, b.Append("],\"changed\":" + changed + ",\"refused\":" + refused + "}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
