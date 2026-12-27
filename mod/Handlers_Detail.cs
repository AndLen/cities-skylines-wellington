// detailpatch and detailinfo: turn on the game's fine (4 m) ground for 1920 m patches, as a city
// does for each tile it owns, so builds can be measured on the ground a player sees in a city.
// See review/game_rules/opp_detail.md. Written for C# 3.

using System;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        // detailpatch all | detailpatch x z [x z ...]   (patch indices 0..8; the centre is 4 4)
        static void Cmd_detailpatch(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    TerrainManager tm = TerrainManager.instance;
                    GameAreaManager am = GameAreaManager.instance;
                    var want = new System.Collections.Generic.List<int>();
                    if (args.Length == 1 && args[0] == "all")
                        for (int z = 0; z < 9; z++) for (int x = 0; x < 9; x++) want.Add(z * 9 + x);
                    else
                        for (int i = 0; i + 1 < args.Length; i += 2)
                        {
                            int x = int.Parse(args[i]), z = int.Parse(args[i + 1]);
                            if (x >= 0 && x <= 8 && z >= 0 && z <= 8) want.Add(z * 9 + x);
                        }
                    int added = 0;
                    foreach (int p in want)
                    {
                        if (tm.m_patches[p].m_simDetailIndex != 0) continue;
                        if (am.m_maxAreaCount <= tm.m_detailPatchCount) am.m_maxAreaCount = tm.m_detailPatchCount + 1;
                        if (tm.SetDetailedPatch(p % 9, p / 9)) added++;
                    }
                    Answer(outPath, "{\"ok\":true,\"added\":" + added + ",\"detail\":" + tm.m_detailPatchCount + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // detailinfo: which patches have fine ground (9 rows, north row last as the game stores them)
        static void Cmd_detailinfo(string[] args, string[] lines, string outPath)
        {
            TerrainManager tm = TerrainManager.instance;
            var sb = new StringBuilder("{\"ok\":true,\"detail\":" + tm.m_detailPatchCount
                + ",\"maxAreaCount\":" + GameAreaManager.instance.m_maxAreaCount + ",\"rows\":[");
            for (int z = 0; z < 9; z++)
            {
                if (z > 0) sb.Append(',');
                sb.Append('"');
                for (int x = 0; x < 9; x++) sb.Append(tm.m_patches[z * 9 + x].m_simDetailIndex != 0 ? '#' : '.');
                sb.Append('"');
            }
            Answer(outPath, sb.Append("]}").ToString());
        }
    }
}
