// Wellington Bridge: lets scripts outside the game send it commands through files.
//
// Scripts write a command file into WellingtonBridge\inbox (next to the game's other files in
// %LOCALAPPDATA%\Colossal Order\Cities_Skylines). Four times a second this mod picks up each
// *.cmd file, runs it and writes the answer to WellingtonBridge\outbox with the same name and
// the extension .out.
//
// The commands themselves live in a second library in WellingtonBridge\handlers. The mod loads
// the newest one, and loads it again whenever a newer one appears, so the commands can change
// without restarting the game. Only this small file needs a restart when it changes.
//
// The commands are pumped from two places. In a loaded map or city the game calls Pump, a
// threading extension, every frame. The game only has threading extensions while a level is
// loaded (SimulationManager.CreateRelay runs on LoadingManager.m_metaDataReady and ReleaseRelay
// on m_levelUnloaded), so in the main menu nothing would listen. Host fills that gap: a
// MonoBehaviour on a GameObject kept with DontDestroyOnLoad, made when the game enables the mod
// (IUserMod.OnEnabled, which PluginManager calls by reflection at start-up) and made again by
// Pump if it is ever gone. Host pumps only while Pump has been silent for a few frames, so in a
// level the commands run where they always have, at the end of SimulationManager.Update. That is
// what lets "newgame" and "loadgame" (mod/Handlers_City.cs) start a city from the main menu.
// The loaded handler library is kept in statics, so it and its waiting jobs carry over a level
// change.
//
// Written for C# 3 and .NET 3.5, which is what the game's Mono runtime supports.

using System;
using System.IO;
using System.Reflection;
using System.Text;
using ColossalFramework.IO;
using ICities;
using UnityEngine;

namespace WellingtonBridge
{
    public class Mod : IUserMod
    {
        public string Name { get { return "Wellington Bridge"; } }
        public string Description { get { return "Takes commands from files so scripts can build and check networks."; } }

        public void OnEnabled() { Host.Ensure(); }
        public void OnDisabled() { Host.Remove(); }
    }

    // Listens for commands when no level is loaded (the main menu); see the top of the file.
    public class Host : MonoBehaviour
    {
        static GameObject go;

        public static bool Alive { get { return go != null; } }

        public static void Ensure()
        {
            try
            {
                if (go != null) return;
                go = new GameObject("WellingtonBridge");
                UnityEngine.Object.DontDestroyOnLoad(go);
                go.AddComponent<Host>();
                Debug.Log("[WellingtonBridge] host object made; commands are taken in the main menu too");
            }
            catch (Exception e) { Debug.Log("[WellingtonBridge] could not make the host object: " + e); }
        }

        public static void Remove()
        {
            try
            {
                if (go != null) UnityEngine.Object.Destroy(go);
                go = null;
            }
            catch (Exception e) { Debug.Log("[WellingtonBridge] could not remove the host object: " + e); }
        }

        void Update()
        {
            // a level's threading extension has the job while the game is calling it
            if (Time.frameCount - Core.LastPumpFrame <= Core.PumpSilenceFrames) return;
            Core.Update("host");
        }
    }

    public static class Bridge
    {
        public const string Version = "2";

        public static string Root { get { return Path.Combine(DataLocation.localApplicationData, "WellingtonBridge"); } }
        public static string Inbox { get { return Path.Combine(Root, "inbox"); } }
        public static string Outbox { get { return Path.Combine(Root, "outbox"); } }
        public static string HandlerDir { get { return Path.Combine(Root, "handlers"); } }

        // Writes a whole file, then renames it into place, so a reader never sees half of it.
        public static void WriteAnswer(string path, string text)
        {
            string tmp = path + ".tmp";
            File.WriteAllText(tmp, text, new UTF8Encoding(false));
            if (File.Exists(path)) File.Delete(path);
            File.Move(tmp, path);
        }

        public static string Quote(string s)
        {
            if (s == null) return "null";
            StringBuilder b = new StringBuilder("\"");
            foreach (char c in s)
            {
                if (c == '"') b.Append("\\\"");
                else if (c == '\\') b.Append("\\\\");
                else if (c == '\n') b.Append("\\n");
                else if (c == '\r') b.Append("\\r");
                else if (c == '\t') b.Append("\\t");
                else if (c < ' ') b.Append("\\u").Append(((int)c).ToString("x4"));
                else b.Append(c);
            }
            return b.Append('"').ToString();
        }

        public static string Error(string message)
        {
            return "{\"ok\":false,\"error\":" + Quote(message) + "}";
        }
    }

    public class Pump : ThreadingExtensionBase
    {
        public override void OnCreated(IThreading threading)
        {
            base.OnCreated(threading);
            Host.Ensure();
        }

        public override void OnUpdate(float realTimeDelta, float simulationTimeDelta)
        {
            Core.LastPumpFrame = Time.frameCount;
            Core.Update("level");
        }
    }

    // Picks up the command files and runs them. Static, so Pump and Host, whichever is pumping,
    // share the loaded handler library.
    public static class Core
    {
        public const int PumpSilenceFrames = 5;
        public static int LastPumpFrame = -1000;

        static int lastFrame = -1;
        static float next;
        static string pumpedBy;
        static string loadedPath;
        static DateTime loadedTime;
        static MethodInfo handle;
        static MethodInfo tick;

        public static void Update(string who)
        {
            if (Time.frameCount == lastFrame) return;
            lastFrame = Time.frameCount;
            pumpedBy = who;
            if (tick != null)
            {
                try { tick.Invoke(null, null); }
                catch (Exception e) { Debug.Log("[WellingtonBridge] tick failed: " + e); tick = null; }
            }
            float now = Time.realtimeSinceStartup;
            if (now < next) return;
            next = now + 0.25f;
            try { Poll(); }
            catch (Exception e) { Debug.Log("[WellingtonBridge] poll failed: " + e); }
        }

        static void Poll()
        {
            Directory.CreateDirectory(Bridge.Inbox);
            Directory.CreateDirectory(Bridge.Outbox);
            Directory.CreateDirectory(Bridge.HandlerDir);
            string[] files = Directory.GetFiles(Bridge.Inbox, "*.cmd");
            if (files.Length == 0) return;
            Array.Sort(files);
            foreach (string f in files)
            {
                string[] lines = File.ReadAllLines(f);
                File.Delete(f);
                string outPath = Path.Combine(Bridge.Outbox, Path.GetFileNameWithoutExtension(f) + ".out");
                Run(lines, outPath);
            }
        }

        static void Run(string[] lines, string outPath)
        {
            string cmd = lines.Length > 0 ? lines[0].Trim() : "";
            if (cmd == "bridge")
            {
                Bridge.WriteAnswer(outPath, "{\"ok\":true,\"bridge\":" + Bridge.Quote(Bridge.Version)
                    + ",\"handlers\":" + Bridge.Quote(loadedPath == null ? null : Path.GetFileName(loadedPath))
                    + ",\"host\":" + (Host.Alive ? "true" : "false")
                    + ",\"pumpedBy\":" + Bridge.Quote(pumpedBy) + "}");
                return;
            }
            string problem = LoadHandlers();
            if (handle == null)
            {
                Bridge.WriteAnswer(outPath, Bridge.Error(problem ?? "no handler library in " + Bridge.HandlerDir));
                return;
            }
            try
            {
                handle.Invoke(null, new object[] { lines, outPath });
            }
            catch (TargetInvocationException e)
            {
                Bridge.WriteAnswer(outPath, Bridge.Error(e.InnerException != null ? e.InnerException.ToString() : e.ToString()));
            }
            catch (Exception e)
            {
                Bridge.WriteAnswer(outPath, Bridge.Error(e.ToString()));
            }
        }

        // Loads the newest handler library if it is newer than the one already loaded.
        // Returns a description of the problem, or null if all is well.
        static string LoadHandlers()
        {
            string newest = null;
            DateTime newestTime = DateTime.MinValue;
            foreach (string f in Directory.GetFiles(Bridge.HandlerDir, "*.dll"))
            {
                DateTime t = File.GetLastWriteTimeUtc(f);
                if (t > newestTime) { newest = f; newestTime = t; }
            }
            if (newest == null) return null;
            if (newest == loadedPath && newestTime == loadedTime) return null;
            try
            {
                Assembly asm = Assembly.Load(File.ReadAllBytes(newest));
                Type t = asm.GetType("WellingtonHandlers.Handlers");
                if (t == null) return "no WellingtonHandlers.Handlers type in " + Path.GetFileName(newest);
                MethodInfo h = t.GetMethod("Handle", BindingFlags.Public | BindingFlags.Static);
                if (h == null) return "no Handle method in " + Path.GetFileName(newest);
                handle = h;
                tick = t.GetMethod("Tick", BindingFlags.Public | BindingFlags.Static);
                loadedPath = newest;
                loadedTime = newestTime;
                Debug.Log("[WellingtonBridge] loaded " + Path.GetFileName(newest));
                return null;
            }
            catch (Exception e)
            {
                return "could not load " + Path.GetFileName(newest) + ": " + e;
            }
        }
    }
}
