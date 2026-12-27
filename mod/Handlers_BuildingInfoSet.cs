// buildinginfoset FROM|TO [dry] [ID ...]
//     Turns buildings of prefab FROM into prefab TO in place (Building.Info), keeping their
//     position, angle, pipe node and everything else, then has the game update them. Only for two
//     prefabs with the same footprint and AI class: Water Treatment Plant and Eco Water Treatment
//     Plant (8 x 9, WaterFacilityAI), Wind Turbine and Advanced Wind Turbine (7 x 7,
//     WindTurbineAI). With IDs only those buildings, otherwise every building of FROM. With dry,
//     only lists them. Added on 13 December when the user asked for the non-polluting versions.
using System;
using System.Collections.Generic;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_buildinginfoset(string[] args, string[] lines, string outPath)
        {
            try
            {
                // the names may hold spaces: everything up to "|" is FROM, then TO up to " dry" or the ids
                string all = string.Join(" ", args);
                int bar = all.IndexOf('|');
                if (bar < 0) { Answer(outPath, Fail("buildinginfoset takes FROM|TO [dry] [ids]")); return; }
                string from = all.Substring(0, bar).Trim();
                string rest = all.Substring(bar + 1).Trim();
                bool dry = false;
                List<ushort> ids = new List<ushort>();
                // peel numbers and "dry" off the end
                List<string> words = new List<string>(rest.Split(' '));
                while (words.Count > 0)
                {
                    string w = words[words.Count - 1];
                    ushort v;
                    if (w == "dry") { dry = true; words.RemoveAt(words.Count - 1); }
                    else if (ushort.TryParse(w, out v)) { ids.Add(v); words.RemoveAt(words.Count - 1); }
                    else break;
                }
                string to = string.Join(" ", words.ToArray()).Trim();
                BuildingInfo a = PrefabCollection<BuildingInfo>.FindLoaded(from), b = PrefabCollection<BuildingInfo>.FindLoaded(to);
                if (a == null || b == null) { Answer(outPath, Fail("no prefab " + (a == null ? from : to))); return; }
                if (a.m_cellWidth != b.m_cellWidth || a.m_cellLength != b.m_cellLength || a.m_buildingAI.GetType() != b.m_buildingAI.GetType())
                { Answer(outPath, Fail("the two differ in footprint or AI")); return; }
                SimulationManager.instance.AddAction(delegate
                {
                    try
                    {
                        BuildingManager bm = BuildingManager.instance;
                        Building[] bs = bm.m_buildings.m_buffer;
                        StringBuilder sb = new StringBuilder("{\"ok\":true,\"dry\":" + (dry ? "true" : "false") + ",\"from\":" + Q(from) + ",\"to\":" + Q(to) + ",\"buildings\":[");
                        int n = 0;
                        for (int i = 1; i < bs.Length; i++)
                        {
                            if ((bs[i].m_flags & Building.Flags.Created) == 0 || bs[i].Info != a) continue;
                            if (ids.Count > 0 && !ids.Contains((ushort)i)) continue;
                            if (!dry)
                            {
                                bs[i].Info = b;
                                bm.UpdateBuilding((ushort)i);
                                bm.UpdateBuildingRenderer((ushort)i, true);
                            }
                            if (n > 0) sb.Append(",");
                            sb.Append(i);
                            n++;
                        }
                        Answer(outPath, sb.Append("],\"count\":" + n + "}").ToString());
                    }
                    catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
                });
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
