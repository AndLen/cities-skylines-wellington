// fps [N]   limit the game to N frames a second, to save power while scripts are only building
//           and checking. 0 takes the limit off. Without N it reports the current limit.
//           The game's own vertical sync is switched off while a limit is set, because Unity
//           ignores the limit otherwise, and switched back on when the limit is taken off.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_fps(string[] args, string[] lines, string outPath)
        {
            try
            {
                if (args.Length > 0)
                {
                    int n = int.Parse(args[0], System.Globalization.CultureInfo.InvariantCulture);
                    if (n > 0) { QualitySettings.vSyncCount = 0; Application.targetFrameRate = n; }
                    else { Application.targetFrameRate = -1; QualitySettings.vSyncCount = 1; }
                }
                Answer(outPath, "{\"ok\":true,\"limit\":" + Application.targetFrameRate
                    + ",\"vsync\":" + QualitySettings.vSyncCount
                    + ",\"now\":" + Mathf.RoundToInt(1f / Mathf.Max(Time.smoothDeltaTime, 0.0001f)) + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
