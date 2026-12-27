// educate [dry]
//     A one-off: every resident of working age or older (Citizen.AgeGroup Young, Adult or Senior)
//     with no schooling gets primary and high school (Education1 and Education2), as nearly every
//     New Zealand adult has. Tourists, the dead and those not yet created are left alone, and so is
//     university (Education3), which adults can now go on to study for. The game's adults never go
//     back to primary or high school (ResidentAI asks for Student1 and Student2 only for children
//     and teens), so a city whose first residents arrived without schooling keeps them that way;
//     on 12 December two-thirds of the 1.5x city's people were uneducated, 27% were out of work and
//     demand was at zero while jobs that needed education stood empty. The district's counts follow
//     at its next update. With dry, only counts.
using System;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static bool InCity()
        {
            return ToolManager.instance.m_properties.m_mode == ItemClass.Availability.Game;
        }

        public static void Cmd_educate(string[] args, string[] lines, string outPath)
        {
            if (!InCity()) { Answer(outPath, Fail("not in a city")); return; }
            bool dry = args.Length > 0 && args[0] == "dry";
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    Citizen[] c = CitizenManager.instance.m_citizens.m_buffer;
                    int residents = 0, adults = 0, raised = 0, unemployedRaised = 0;
                    for (int i = 1; i < c.Length; i++)
                    {
                        Citizen.Flags f = c[i].m_flags;
                        if ((f & Citizen.Flags.Created) == 0 || (f & (Citizen.Flags.Tourist | Citizen.Flags.Dead)) != 0) continue;
                        residents++;
                        Citizen.AgeGroup g = Citizen.GetAgeGroup(c[i].Age);
                        if (g != Citizen.AgeGroup.Young && g != Citizen.AgeGroup.Adult && g != Citizen.AgeGroup.Senior) continue;
                        adults++;
                        if (c[i].Education1 || c[i].Education2 || c[i].Education3) continue;
                        raised++;
                        if (c[i].Unemployed != 0) unemployedRaised++;
                        if (!dry) { c[i].Education1 = true; c[i].Education2 = true; }
                    }
                    Answer(outPath, "{\"ok\":true,\"dry\":" + (dry ? "true" : "false") + ",\"residents\":" + residents + ",\"adults\":" + adults
                        + ",\"raised\":" + raised + ",\"unemployedAmongThem\":" + unemployedRaised + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
