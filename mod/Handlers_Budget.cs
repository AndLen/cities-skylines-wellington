// budget SERVICE [PCT]
//     A service's budget, day and night (EconomyManager.SetBudget; 50 to 150, the game's slider range),
//     by ItemClass.Service name (Education, HealthCare, PoliceDepartment, ...). Without PCT, answers it.
// emptying ID [0|1]
//     Sets a landfill or cemetery emptying, or stops it (the building's own Empty button,
//     BuildingAI.SetEmptying); without 0|1, answers whether it is.
// policy NAME [0|1]
//     A city-wide policy (DistrictManager.SetCityPolicy / UnsetCityPolicy), by DistrictPolicies.Policies
//     name (EducationBoost, ...). Without 0|1, answers whether it is set.
using System;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_budget(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 1) { Answer(outPath, Fail("budget takes a service name and a budget from 50 to 150")); return; }
            ItemClass.Service service;
            try { service = (ItemClass.Service)Enum.Parse(typeof(ItemClass.Service), args[0], true); }
            catch (Exception) { Answer(outPath, Fail("no service called " + args[0])); return; }
            int pct = -1;
            if (args.Length > 1 && (!int.TryParse(args[1], out pct) || pct < 50 || pct > 150))
            { Answer(outPath, Fail("the budget is from 50 to 150")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    EconomyManager em = EconomyManager.instance;
                    int day = em.GetBudget(service, ItemClass.SubService.None, false), night = em.GetBudget(service, ItemClass.SubService.None, true);
                    if (pct >= 0)
                    {
                        em.SetBudget(service, ItemClass.SubService.None, pct, false);
                        em.SetBudget(service, ItemClass.SubService.None, pct, true);
                    }
                    Answer(outPath, "{\"ok\":true,\"service\":" + Q(service.ToString()) + ",\"was\":[" + day + "," + night + "],\"now\":["
                        + em.GetBudget(service, ItemClass.SubService.None, false) + "," + em.GetBudget(service, ItemClass.SubService.None, true) + "]}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_emptying(string[] args, string[] lines, string outPath)
        {
            ushort id;
            if (args.Length < 1 || !ushort.TryParse(args[0], out id)) { Answer(outPath, Fail("emptying takes a building id and 0 or 1")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Building[] bb = BuildingManager.instance.m_buildings.m_buffer;
                    bool was = (bb[id].m_flags & Building.Flags.Downgrading) != 0;
                    if (args.Length > 1) bb[id].Info.m_buildingAI.SetEmptying(id, ref bb[id], args[1] != "0");
                    Answer(outPath, "{\"ok\":true,\"name\":" + Q(bb[id].Info.name) + ",\"was\":" + (was ? "true" : "false") + ",\"now\":" + ((bb[id].m_flags & Building.Flags.Downgrading) != 0 ? "true" : "false") + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_policy(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 1) { Answer(outPath, Fail("policy takes a policy name and 0 or 1")); return; }
            DistrictPolicies.Policies p;
            try { p = (DistrictPolicies.Policies)Enum.Parse(typeof(DistrictPolicies.Policies), args[0], true); }
            catch (Exception) { Answer(outPath, Fail("no policy called " + args[0])); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    DistrictManager dm = DistrictManager.instance;
                    bool was = dm.IsCityPolicySet(p);
                    if (args.Length > 1) { if (args[1] == "0") dm.UnsetCityPolicy(p); else dm.SetCityPolicy(p); }
                    Answer(outPath, "{\"ok\":true,\"policy\":" + Q(p.ToString()) + ",\"was\":" + (was ? "true" : "false") + ",\"now\":" + (dm.IsCityPolicySet(p) ? "true" : "false") + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
