// Concrete median at load: when a map or city has loaded, asks the handlers library
// (mod/Handlers_Median.cs, MedianForLoad) to give the UK two-way motorway pieces their concrete
// median if the map carries the marker that "game.py median on" writes, and when the level
// unloads asks it to put the pieces back (MedianForUnload). Those two calls also start and stop
// the drawn median paths of the default build (mod/Handlers_Medians.cs, MediansForLoad and
// MediansForUnload), so this file did not need to change for them.
//
// Why here and why then, from the decompiled game:
//  - ILoadingExtension.OnLevelLoaded runs from LoadingManager.LoadLevelComplete on the main thread
//    (LoadingWrapper.OnLevelLoaded), for the Map Editor and for a city alike, after the custom
//    assets (the UK pack) are loaded and the network has been bound and drawn once. Changing how
//    a NetInfo looks then is safe: nothing about it is saved, so the map still names the pack's
//    own pieces, and a player without our mod gets the pack's grass median.
//  - NetInfo objects survive the next load when the environment stays the same
//    (LoadLevelCoroutine only calls DestroyAllPrefabs on an environment or theme change), so
//    OnLevelUnloading puts them back and every load starts from the pack's own pieces.
//  - The game only looks for ILoadingExtension in mods it loaded itself, so this lives in the
//    bridge library, and a change here needs a game restart. The work is in the handlers library,
//    which can be rebuilt while the game runs.
//
// If no handlers library can be found this does nothing, and the roads keep the pack's look.
//
// Written for C# 3 and .NET 3.5, like Bridge.cs.

using System;
using System.IO;
using System.Reflection;
using ICities;
using UnityEngine;

namespace WellingtonBridge
{
    public class MedianLoad : LoadingExtensionBase
    {
        public override void OnLevelLoaded(LoadMode mode)
        {
            Call("MedianForLoad");
        }

        public override void OnLevelUnloading()
        {
            Call("MedianForUnload");
        }

        static void Call(string name)
        {
            try
            {
                MethodInfo m = Find(name);
                if (m == null)
                {
                    Debug.Log("[WellingtonBridge] median: no handlers library with " + name + "; the roads keep the pack's look");
                    return;
                }
                string json = (string)m.Invoke(null, null);
                Debug.Log("[WellingtonBridge] median " + name + ": " + json);
            }
            catch (Exception e)
            {
                Debug.LogException(e is TargetInvocationException && e.InnerException != null ? e.InnerException : e);
            }
        }

        // The newest loaded copy of the handlers' method, or the newest library in
        // WellingtonBridge\handlers loaded now (as Bridge_PaintSave.cs RegisterLayer does). The
        // handlers keep their state in AppDomain data, so a second copy of the library is harmless.
        static MethodInfo Find(string name)
        {
            MethodInfo found = null;
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t;
                try { t = a.GetType("WellingtonHandlers.Handlers"); }
                catch (Exception) { continue; }
                if (t == null) continue;
                MethodInfo f = t.GetMethod(name, BindingFlags.Public | BindingFlags.Static);
                if (f != null) found = f;      // the last loaded wins
            }
            if (found != null || !Directory.Exists(Bridge.HandlerDir)) return found;
            string newest = null;
            DateTime newestTime = DateTime.MinValue;
            foreach (string f in Directory.GetFiles(Bridge.HandlerDir, "*.dll"))
            {
                DateTime t = File.GetLastWriteTimeUtc(f);
                if (t > newestTime) { newest = f; newestTime = t; }
            }
            if (newest == null) return null;
            Type ht = Assembly.Load(File.ReadAllBytes(newest)).GetType("WellingtonHandlers.Handlers");
            return ht == null ? null : ht.GetMethod(name, BindingFlags.Public | BindingFlags.Static);
        }
    }
}
