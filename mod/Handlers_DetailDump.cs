// detaildump x0 z0 x1 z1  (the file path may follow on a data line)
//
// Writes the fine (4 m) ground the game shows in a city's bought tiles, through
// TerrainManager.GetDetailHeight, for the box of 4 m grid points x0..x1, z0..z1 (0 to 4320,
// x east, z north; point 2160,2160 is the centre of the map). Outside detail patches the game
// answers with its 16 m ground sampled there, as it does itself. Little-endian 16-bit raw
// values (metres x 64), row by row from z0, x fastest. Read only: it changes nothing.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.IO;
using ColossalFramework;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_detaildump(string[] args, string[] lines, string outPath)
        {
            try
            {
                if (args.Length < 4) { Answer(outPath, Fail("detaildump x0 z0 x1 z1 (4 m grid points, 0 to 4320)")); return; }
                int x0 = Math.Max(0, int.Parse(args[0])), z0 = Math.Max(0, int.Parse(args[1]));
                int x1 = Math.Min(4320, int.Parse(args[2])), z1 = Math.Min(4320, int.Parse(args[3]));
                if (x1 < x0 || z1 < z0) { Answer(outPath, Fail("empty box")); return; }
                string path = lines.Length > 1 ? lines[1].Trim() : "";
                if (path.Length == 0)
                    path = Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(outPath)), "detaildump.raw");
                TerrainManager tm = TerrainManager.instance;
                int nx = x1 - x0 + 1, nz = z1 - z0 + 1;
                byte[] bytes = new byte[nx * nz * 2];
                long sum = 0;
                int at = 0;
                for (int z = z0; z <= z1; z++)
                    for (int x = x0; x <= x1; x++)
                    {
                        int v = Math.Max(0, Math.Min(65535, (int)tm.GetDetailHeight(x, z)));
                        bytes[at++] = (byte)(v & 255); bytes[at++] = (byte)(v >> 8);
                        sum += v;
                    }
                string tmp = path + ".tmp";
                File.WriteAllBytes(tmp, bytes);
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmp, path);
                Answer(outPath, "{\"ok\":true,\"path\":" + Q(path) + ",\"nx\":" + nx + ",\"nz\":" + nz
                    + ",\"sum\":" + sum + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
