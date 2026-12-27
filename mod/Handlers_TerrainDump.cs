// terraindump [final|raw|raw2|backup]  (the file path may follow on a data line)
//
// Writes one of the game's terrain height arrays to a file as raw little-endian 16-bit values,
// 1081 x 1081 of them, south row first (the game's own order: index = j * 1081 + i). Heights
// are raw units, metres x 64. This is far faster than reading the same cells with terrainget,
// which sends every height as text.
//
// Without a word it writes FinalHeights, the ground the game shows. "raw" writes RawHeights.
// The path comes on the line after the command, since paths may hold spaces; without it the
// file is terraindump_<which>.raw in the WellingtonBridge folder, beside the inbox and outbox.
// The answer gives the path, the resolution, the byte count, the sum of the values and an
// FNV-1a 32-bit hash of the bytes written, which scripts/game.py checks against the file.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.IO;
using ColossalFramework;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_terraindump(string[] args, string[] lines, string outPath)
        {
            try
            {
                string which = args.Length > 0 ? args[0] : "final";
                ushort[] heights = which == "final" ? TerrainManager.instance.FinalHeights
                                 : which == "raw" ? TerrainManager.instance.RawHeights
                                 : which == "raw2" ? TerrainManager.instance.RawHeights2
                                 : which == "backup" ? TerrainManager.instance.BackupHeights
                                 : null;
                if (heights == null) { Answer(outPath, Fail("terraindump takes final, raw, raw2 or backup")); return; }

                string path = lines.Length > 1 ? lines[1].Trim() : "";
                if (path.Length == 0)
                    path = Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(outPath)), "terraindump_" + which + ".raw");

                int n = TrRes * TrRes;
                byte[] bytes = new byte[n * 2];
                long sum = 0;
                uint hash = 2166136261;
                for (int at = 0; at < n; at++)
                {
                    ushort v = heights[at];
                    byte lo = (byte)(v & 255), hi = (byte)(v >> 8);
                    bytes[2 * at] = lo; bytes[2 * at + 1] = hi;
                    sum += v;
                    hash = (hash ^ lo) * 16777619;
                    hash = (hash ^ hi) * 16777619;
                }

                // write beside the target and move it into place, so a reader never sees half a file
                string tmp = path + ".tmp";
                File.WriteAllBytes(tmp, bytes);
                if (File.Exists(path)) File.Delete(path);
                File.Move(tmp, path);

                Answer(outPath, "{\"ok\":true,\"path\":" + Q(path) + ",\"which\":" + Q(which)
                    + ",\"resolution\":" + TrRes + ",\"bytes\":" + bytes.Length
                    + ",\"sum\":" + sum + ",\"fnv1a\":" + hash + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
