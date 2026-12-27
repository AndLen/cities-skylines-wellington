// outsideforce NODE [NODE ...]
//     Makes the outside connection building for outside nodes that have none (ForceOutsideBuilding,
//     as outside connect does for roads and rail), then updates the node so its AI sets the
//     building's Incoming and Outgoing flags. Found on 13 December: the 1.5x map's airplane path and
//     ship path ends at the map edge had the Outside flag but no building, so the airport had no
//     flights (TransportStationAI only sends and receives vehicles through outside connection
//     buildings).
using System;
using System.Collections.Generic;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_outsideforce(string[] args, string[] lines, string outPath)
        {
            List<ushort> ids = new List<ushort>();
            foreach (string a in args) { ushort v; if (ushort.TryParse(a, out v)) ids.Add(v); }
            if (ids.Count == 0) { Answer(outPath, Fail("outsideforce takes node ids")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    BuildingManager bm = BuildingManager.instance;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":[");
                    for (int k = 0; k < ids.Count; k++)
                    {
                        ushort id = ids[k];
                        bool made = ForceOutsideBuilding(id);
                        nm.UpdateNode(id);
                        ushort bid = nm.m_nodes.m_buffer[id].m_building;
                        if (k > 0) b.Append(",");
                        b.Append("{\"node\":" + id + ",\"made\":" + (made ? "true" : "false") + ",\"building\":" + bid
                            + ",\"prefab\":" + Q(bid != 0 && bm.m_buildings.m_buffer[bid].Info != null ? bm.m_buildings.m_buffer[bid].Info.name : null)
                            + ",\"flags\":" + Q(bid != 0 ? bm.m_buildings.m_buffer[bid].m_flags.ToString() : null) + "}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
