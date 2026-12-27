// stationlinks [relay|send|supply] BUILDING [BUILDING ...], or "all" for every station of the city or map
//     The hidden links a station, harbour or airport lays between its stops and the outside
//     connections (TransportStationAI.CreateConnectionLines): for each, its ends, whether the game
//     found a path along it and how long that path is. Vehicles only come and go along links that
//     have a path, so this shows whether planes, ships and trains can reach a station without
//     waiting for a passenger. Also the building's production rate and problems.
//     "relay" lays them afresh first, as the game does when a station is emptied and filled again
//     (SetEmptying). The game lays them only when a station is placed or moved, so one placed before
//     the map had its outside connections never gets any (found on 27 December 2026: no station,
//     harbour or airport saved with the 1.5x maps had a link, so nothing came from outside).
//     "send" asks for one vehicle from outside along each incoming link that has a path, as the game
//     does once a passenger has waited long enough.
//     "supply" fills the building's stores of power and water, so a test city needs no utilities.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_stationlinks(string[] args, string[] lines, string outPath)
        {
            bool relay = args.Length > 0 && args[0] == "relay", send = args.Length > 0 && args[0] == "send", supply = args.Length > 0 && args[0] == "supply";
            if (relay || send || supply) { string[] rest = new string[args.Length - 1]; Array.Copy(args, 1, rest, 0, rest.Length); args = rest; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    Building[] bs = BuildingManager.instance.m_buildings.m_buffer;
                    if (args.Length == 1 && args[0] == "all")
                    {
                        List<string> all = new List<string>();
                        for (int i = 1; i < bs.Length; i++)
                            if ((bs[i].m_flags & Building.Flags.Created) != 0 && bs[i].Info != null && bs[i].Info.m_buildingAI is TransportStationAI) all.Add(i.ToString());
                        args = all.ToArray();
                    }
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"stations\":[");
                    for (int a = 0; a < args.Length; a++)
                    {
                        ushort id = ushort.Parse(args[a]);
                        if (supply) { bs[id].m_waterBuffer = 60000; bs[id].m_electricityBuffer = 60000; }
                        if (relay && bs[id].Info != null && bs[id].Info.m_buildingAI is TransportStationAI)
                        {
                            bs[id].Info.m_buildingAI.SetEmptying(id, ref bs[id], true);
                            bs[id].Info.m_buildingAI.SetEmptying(id, ref bs[id], false);
                        }
                        if (a > 0) b.Append(",");
                        b.Append("{\"id\":").Append(id).Append(",\"name\":").Append(Q(bs[id].Info != null ? bs[id].Info.name : null))
                         .Append(",\"rate\":").Append(bs[id].m_productionRate).Append(",\"flags\":").Append(Q(bs[id].m_flags.ToString()))
                         .Append(",\"problems\":").Append(Q(bs[id].m_problems.ToString())).Append(",\"links\":[");
                        bool first = true; int guard = 0;
                        for (ushort n = bs[id].m_netNode; n != 0 && ++guard < 32768; n = nm.m_nodes.m_buffer[n].m_nextBuildingNode)
                        {
                            NetInfo ni = nm.m_nodes.m_buffer[n].Info;
                            if (ni == null || ni.m_class.m_layer != ItemClass.Layer.PublicTransport) continue;
                            for (int i = 0; i < 8; i++)
                            {
                                ushort s = nm.m_nodes.m_buffer[n].GetSegment(i);
                                if (s == 0 || nm.m_segments.m_buffer[s].m_startNode != n) continue;
                                Vector3 p = nm.m_nodes.m_buffer[n].m_position;
                                Vector3 q = nm.m_nodes.m_buffer[nm.m_segments.m_buffer[s].m_endNode].m_position;
                                uint path = nm.m_segments.m_buffer[s].m_path;
                                if (!first) b.Append(","); first = false;
                                b.Append("{\"net\":").Append(Q(ni.name)).Append(",\"from\":[").Append(F(p.x)).Append(",").Append(F(p.z))
                                 .Append("],\"to\":[").Append(F(q.x)).Append(",").Append(F(q.z))
                                 .Append("],\"failed\":").Append((nm.m_segments.m_buffer[s].m_flags & NetSegment.Flags.PathFailed) != 0 ? "true" : "false")
                                 .Append(",\"path\":").Append(path)
                                 .Append(",\"length\":").Append(path != 0 ? F(PathManager.instance.m_pathUnits.m_buffer[path].m_length) : "0")
                                 .Append(send ? ",\"sent\":" + (HbSend(id, ref bs[id], n, s) ? "true" : "false") : "").Append(",\"wait\":").Append(nm.m_nodes.m_buffer[n].m_maxWaitTime).Append("}");
                            }
                        }
                        b.Append("]}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // TransportStationAI.CreateIncomingVehicle for a link that starts nearer the outside connection
        static bool HbSend(ushort id, ref Building data, ushort start, ushort seg)
        {
            NetManager nm = NetManager.instance;
            Vector3 p = nm.m_nodes.m_buffer[start].m_position, q = nm.m_nodes.m_buffer[nm.m_segments.m_buffer[seg].m_endNode].m_position;
            if ((p - data.m_position).sqrMagnitude <= (q - data.m_position).sqrMagnitude) return false;
            if ((nm.m_segments.m_buffer[seg].m_flags & NetSegment.Flags.PathFailed) != 0) return false;
            MethodInfo m = typeof(TransportStationAI).GetMethod("CreateIncomingVehicle", BindingFlags.NonPublic | BindingFlags.Instance);
            object[] a = new object[] { id, data, start, (int)nm.m_segments.m_buffer[seg].m_trafficLightState0 };
            bool ok = (bool)m.Invoke(data.Info.m_buildingAI, a);
            return ok;
        }
    }
}
