// unoriginal [dry]
//     Clears the Original flag from the service buildings that came with the map (stations,
//     harbours, cargo terminals, the airport and the like), so they can be clicked in a city. In
//     Game mode the default tool ignores every building with that flag
//     (DefaultTool.GetBuildingIgnoreFlags returns Building.Flags.Original), which is meant for map
//     props but also catches the stations and harbours make_stations.py and make_harbour.py put on
//     the map in the Map Editor. Buildings with the Untouchable flag (the outside connections) and
//     zoned buildings are left alone. With dry, only lists them.
using System;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_unoriginal(string[] args, string[] lines, string outPath)
        {
            bool dry = args.Length > 0 && args[0] == "dry";
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Building[] bs = BuildingManager.instance.m_buildings.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false") + ",\"buildings\":[");
                    int n = 0;
                    for (int i = 1; i < bs.Length; i++)
                    {
                        Building.Flags f = bs[i].m_flags;
                        if ((f & Building.Flags.Created) == 0 || (f & Building.Flags.Original) == 0 || (f & Building.Flags.Untouchable) != 0) continue;
                        if (bs[i].Info == null || bs[i].m_parentBuilding != 0) continue;
                        ItemClass.Service s = bs[i].Info.m_class.m_service;
                        if (s == ItemClass.Service.Residential || s == ItemClass.Service.Commercial || s == ItemClass.Service.Industrial || s == ItemClass.Service.Office) continue;
                        if (!dry) bs[i].m_flags = f & ~Building.Flags.Original;
                        if (n > 0) b.Append(",");
                        b.Append("{\"id\":" + i + ",\"name\":" + Q(bs[i].Info.name) + ",\"service\":" + Q(s.ToString()) + "}");
                        n++;
                    }
                    Answer(outPath, b.Append("],\"count\":" + n + "}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
