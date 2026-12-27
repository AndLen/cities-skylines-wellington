// ages
//     The city's people by age group, and the births and deaths the game counted in its last
//     period (district 0's DistrictAgeData m_finalCount), for telling a death wave from people
//     moving out. Added on 13 December 2026 when the population fell from 101,000 to 97,700.
using System;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_ages(string[] args, string[] lines, string outPath)
        {
            try
            {
                District d = DistrictManager.instance.m_districts.m_buffer[0];
                Answer(outPath, "{\"ok\":true,\"children\":" + d.m_childData.m_finalCount + ",\"teens\":" + d.m_teenData.m_finalCount
                    + ",\"young\":" + d.m_youngData.m_finalCount + ",\"adults\":" + d.m_adultData.m_finalCount + ",\"seniors\":" + d.m_seniorData.m_finalCount
                    + ",\"births\":" + d.m_birthData.m_finalCount + ",\"deaths\":" + d.m_deathData.m_finalCount
                    + ",\"deadSeniors\":" + d.m_deadSeniorsData.m_finalCount + ",\"ageAtDeath\":" + d.m_ageAtDeathData.m_finalCount
                    + ",\"seniorsSick\":" + d.m_seniorSickData.m_finalCount + ",\"population\":" + d.m_populationData.m_finalCount + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
