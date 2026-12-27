// limits
//     How full the game's fixed-size buffers are: path units (the "path limit" warning), vehicles,
//     parked cars, citizen instances (people walking or riding), citizens, citizen units, buildings,
//     segments and nodes, each as count and size. Also counts vehicles by service, to see which
//     services' trucks and cars use the most.
using System;
using System.Collections.Generic;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_limits(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    StringBuilder b = new StringBuilder("{\"ok\":true");
                    PathManager pm = PathManager.instance;
                    VehicleManager vm = VehicleManager.instance;
                    CitizenManager cm = CitizenManager.instance;
                    b.Append(",\"pathUnits\":[" + pm.m_pathUnitCount + "," + pm.m_pathUnits.m_size + "]");
                    b.Append(",\"vehicles\":[" + vm.m_vehicleCount + "," + vm.m_vehicles.m_size + "]");
                    b.Append(",\"parked\":[" + vm.m_parkedCount + "," + vm.m_parkedVehicles.m_size + "]");
                    b.Append(",\"instances\":[" + cm.m_instanceCount + "," + cm.m_instances.m_size + "]");
                    b.Append(",\"citizens\":[" + cm.m_citizenCount + "," + cm.m_citizens.m_size + "]");
                    b.Append(",\"units\":[" + cm.m_unitCount + "," + cm.m_units.m_size + "]");
                    b.Append(",\"buildings\":[" + BuildingManager.instance.m_buildingCount + "," + BuildingManager.instance.m_buildings.m_size + "]");
                    b.Append(",\"segments\":[" + NetManager.instance.m_segmentCount + "," + NetManager.instance.m_segments.m_size + "]");
                    b.Append(",\"nodes\":[" + NetManager.instance.m_nodeCount + "," + NetManager.instance.m_nodes.m_size + "]");
                    Dictionary<string, int> by = new Dictionary<string, int>();
                    Vehicle[] vs = vm.m_vehicles.m_buffer;
                    for (int i = 1; i < vs.Length; i++)
                    {
                        if ((vs[i].m_flags & Vehicle.Flags.Created) == 0 || vs[i].Info == null) continue;
                        string k = vs[i].Info.m_class.m_service.ToString();
                        if (vs[i].Info.m_class.m_service == ItemClass.Service.Residential || vs[i].Info.m_class.m_service == ItemClass.Service.PublicTransport)
                            k += "/" + vs[i].Info.m_class.m_subService;
                        int c; by.TryGetValue(k, out c); by[k] = c + 1;
                    }
                    b.Append(",\"vehiclesBy\":{");
                    bool first = true;
                    foreach (KeyValuePair<string, int> kv in by)
                    {
                        if (!first) b.Append(",");
                        first = false;
                        b.Append(Q(kv.Key) + ":" + kv.Value);
                    }
                    Answer(outPath, b.Append("}}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
