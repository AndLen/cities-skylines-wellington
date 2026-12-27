// demand [patches]
//     The zone demand the game shows in its RCI bars (ZoneManager m_actualResidentialDemand,
//     m_actualCommercialDemand, m_actualWorkplaceDemand, 0 to 100) and the raw values behind them,
//     with the city's population, households, jobs (empty ones by zone) and unemployment, and for each
//     education level (none, elementary, high school, university) the people, eligible workers,
//     unemployed and homeless, from district 0. "targets" are the game's own targets (ZoneManager's
//     private Calculate*Demand, which the bars move towards by 2 every 256 frames), and "offsets"
//     the tax and policy offsets added for the raw values. Each new zoned building takes 5 off its
//     bar, so a bar near 0 with a high target means buildings are going up as fast as demand comes.
// demand patches
//     Adds the demand extensions and the Harmony patches on ZoneManager, District or any method
//     named *Demand*, with their owners (none of the city's mods touch demand, 12 December).
using System;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static string Ed(DistrictEducationData e)
        {
            return "{\"people\":" + e.m_finalCount + ",\"eligibleWorkers\":" + e.m_finalEligibleWorkers + ",\"unemployed\":" + e.m_finalUnemployed + ",\"homeless\":" + e.m_finalHomeless + "}";
        }

        static string Hooks(ZoneManager z)
        {
            StringBuilder b = new StringBuilder("[");
            var F = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Public;
            object w = z.m_DemandWrapper;
            for (Type t = w.GetType(); t != null; t = t.BaseType)
                foreach (var f in t.GetFields(F))
                {
                    var list = f.GetValue(w) as System.Collections.IEnumerable;
                    if (list == null || f.FieldType == typeof(string)) continue;
                    foreach (object o in list) { if (b.Length > 1) b.Append(","); b.Append(Q(f.Name + ": " + (o == null ? "null" : o.GetType().FullName + " in " + o.GetType().Assembly.GetName().Name))); }
                }
            return b.Append("]").ToString();
        }

        // Harmony patches on methods of ZoneManager, District or with Demand in their names, with their owners.
        static string Patches()
        {
            StringBuilder b = new StringBuilder("[");
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type h = asm.GetType("HarmonyLib.Harmony");
                if (h == null) continue;
                var all = h.GetMethod("GetAllPatchedMethods", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public);
                var info = h.GetMethod("GetPatchInfo", System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public);
                if (all == null || info == null) continue;
                foreach (object o in (System.Collections.IEnumerable)all.Invoke(null, null))
                {
                    var m = o as System.Reflection.MethodBase;
                    if (m == null) continue;
                    string dt = m.DeclaringType == null ? "" : m.DeclaringType.Name;
                    if (dt != "ZoneManager" && dt != "District" && m.Name.IndexOf("Demand", StringComparison.OrdinalIgnoreCase) < 0) continue;
                    object pi = info.Invoke(null, new object[] { m });
                    string owners = "";
                    var op = pi == null ? null : pi.GetType().GetProperty("Owners");
                    if (op != null) foreach (object ow in (System.Collections.IEnumerable)op.GetValue(pi, null)) owners += ow + " ";
                    if (b.Length > 1) b.Append(",");
                    b.Append(Q(asm.GetName().Name + ": " + dt + "." + m.Name + " by " + owners.Trim()));
                }
            }
            return b.Append("]").ToString();
        }

        static int Target(ZoneManager z, string name)
        {
            var m = typeof(ZoneManager).GetMethod(name, System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
            object[] a = new object[] { DistrictManager.instance.m_districts.m_buffer[0] };
            return (int)m.Invoke(z, a);
        }

        public static void Cmd_demand(string[] args, string[] lines, string outPath)
        {
            try
            {
                ZoneManager z = ZoneManager.instance;
                District d = DistrictManager.instance.m_districts.m_buffer[0];
                Answer(outPath, "{\"ok\":true,\"residential\":" + z.m_actualResidentialDemand + ",\"commercial\":" + z.m_actualCommercialDemand
                    + ",\"workplace\":" + z.m_actualWorkplaceDemand + ",\"rawResidential\":" + z.m_residentialDemand
                    + ",\"rawCommercial\":" + z.m_commercialDemand + ",\"rawWorkplace\":" + z.m_workplaceDemand
                    + ",\"population\":" + d.m_populationData.m_finalCount
                    + ",\"households\":" + d.m_residentialData.m_finalHomeOrWorkCount + ",\"emptyHomes\":" + d.m_residentialData.m_finalEmptyCount
                    + ",\"workplaces\":" + (d.m_commercialData.m_finalHomeOrWorkCount + d.m_industrialData.m_finalHomeOrWorkCount + d.m_officeData.m_finalHomeOrWorkCount)
                    + ",\"emptyWorkplaces\":" + (d.m_commercialData.m_finalEmptyCount + d.m_industrialData.m_finalEmptyCount + d.m_officeData.m_finalEmptyCount)
                    + ",\"unemployment\":" + d.GetUnemployment()
                    + (args.Length > 0 && args[0] == "patches" ? ",\"hooks\":" + Hooks(z) + ",\"patches\":" + Patches() : "")
                    + ",\"targets\":[" + Target(z, "CalculateResidentialDemand") + "," + Target(z, "CalculateCommercialDemand") + "," + Target(z, "CalculateWorkplaceDemand") + "]"
                    + ",\"offsets\":[" + d.CalculateResidentialDemandOffset() + "," + d.CalculateCommercialDemandOffset() + "," + d.CalculateWorkplaceDemandOffset() + "]"
                    + ",\"unemployedAll\":" + (d.m_educated0Data.m_finalUnemployed + d.m_educated1Data.m_finalUnemployed + d.m_educated2Data.m_finalUnemployed + d.m_educated3Data.m_finalUnemployed)
                    + ",\"homelessAll\":" + (d.m_educated0Data.m_finalHomeless + d.m_educated1Data.m_finalHomeless + d.m_educated2Data.m_finalHomeless + d.m_educated3Data.m_finalHomeless)
                    + ",\"playerJobs\":[" + d.m_playerData.m_finalHomeOrWorkCount + "," + d.m_playerData.m_finalEmptyCount + "]"
                    + ",\"visitor\":[" + d.m_visitorData.m_finalHomeOrWorkCount + "," + d.m_visitorData.m_finalEmptyCount + "]"
                    + ",\"jobsEmpty\":{\"commercial\":" + d.m_commercialData.m_finalEmptyCount + ",\"industrial\":" + d.m_industrialData.m_finalEmptyCount
                    + ",\"office\":" + d.m_officeData.m_finalEmptyCount + "}"
                    + ",\"jobs\":{\"commercial\":" + d.m_commercialData.m_finalHomeOrWorkCount + ",\"industrial\":" + d.m_industrialData.m_finalHomeOrWorkCount
                    + ",\"office\":" + d.m_officeData.m_finalHomeOrWorkCount + "}"
                    + ",\"byEducation\":[" + Ed(d.m_educated0Data) + "," + Ed(d.m_educated1Data) + "," + Ed(d.m_educated2Data) + "," + Ed(d.m_educated3Data) + "]}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
