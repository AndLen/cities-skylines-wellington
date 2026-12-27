// edgefog [0|1]
//     The game's fog at the map's edge (FogProperties.m_edgeFog, the classic fog, and FogEffect.m_edgeFog,
//     the volume fog; each drawn by the camera's fog shader from these flags every frame). The Map
//     Editor never draws it; a city does. With 0 or 1 it sets both on every instance and keeps the
//     choice in WellingtonBridge\edgefog.txt, which MedianForLoad applies again at every level load
//     (the game resets them from the prefabs). Without an argument it answers the current state.
using System;
using System.IO;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static string EdgeFogFile()
        {
            return Path.Combine(Path.Combine(ColossalFramework.IO.DataLocation.localApplicationData, "WellingtonBridge"), "edgefog.txt");
        }

        static int ApplyEdgeFog(bool on)
        {
            int n = 0;
            foreach (FogProperties f in UnityEngine.Object.FindObjectsOfType<FogProperties>()) { f.m_edgeFog = on; n++; }
            foreach (FogEffect f in UnityEngine.Object.FindObjectsOfType<FogEffect>()) { f.m_edgeFog = on; n++; }
            return n;
        }

        // called at level load: the saved choice, if there is one
        public static string EdgeFogForLoad()
        {
            string p = EdgeFogFile();
            if (!File.Exists(p)) return "null";
            bool on = File.ReadAllText(p).Trim() != "0";
            int n = ApplyEdgeFog(on);
            return "{\"edgeFog\":" + (on ? "true" : "false") + ",\"set\":" + n + "}";
        }

        public static void Cmd_edgefog(string[] args, string[] lines, string outPath)
        {
            try
            {
                if (args.Length > 0)
                {
                    bool on = args[0] != "0";
                    int n = ApplyEdgeFog(on);
                    File.WriteAllText(EdgeFogFile(), on ? "1" : "0");
                    Answer(outPath, "{\"ok\":true,\"edgeFog\":" + (on ? "true" : "false") + ",\"set\":" + n + ",\"kept\":" + Q(EdgeFogFile()) + "}");
                    return;
                }
                string b = "{\"ok\":true,\"instances\":[";
                bool first = true;
                foreach (FogProperties f in UnityEngine.Object.FindObjectsOfType<FogProperties>()) { b += (first ? "" : ",") + "{\"FogProperties\":" + (f.m_edgeFog ? "true" : "false") + "}"; first = false; }
                foreach (FogEffect f in UnityEngine.Object.FindObjectsOfType<FogEffect>()) { b += (first ? "" : ",") + "{\"FogEffect\":" + (f.m_edgeFog ? "true" : "false") + "}"; first = false; }
                Answer(outPath, b + "]}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
