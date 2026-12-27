// Saved paint: the handlers' side of mod/Bridge_PaintSave.cs, which keeps the painted surface
// (gravel, ruined ground and the rest) in a saved map or city and paints it back on load.
//
//   paintsaved
//            reports what the bridge saved and loaded in this run of the game (the time, the
//            game's mode, the bytes and the painted cells of each surface, how many cells
//            changed and blocks were redrawn on load, and whether the layer for bought tiles was
//            registered), whether the map in memory holds a saved entry and how big it is, the
//            painted cells in the game now, and the bytes a save would write now. If the bridge
//            in the game predates saved paint it says so: build_mod.py installs the new bridge,
//            which the game loads at its next start.
//
// PsLayerForLoad is called by the bridge while a map or city loads, to register PtSurfaceLayer
// (Handlers_Paint.cs) before it redraws the ground, so the paint shows in a city's bought tiles.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Reflection;
using System.Text;
using System.Threading;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        const string PsDataId = "WellingtonBridge.SurfacePaint";   // PaintSave.DataId in the bridge

        // Called by the bridge on the simulation thread while a map loads. Returns JSON.
        public static string PsLayerForLoad()
        {
            bool changed = PtSetLayer(true);
            return "{\"registered\":true,\"new\":" + (changed ? "true" : "false") + "," + PtLayerJson() + "}";
        }

        static Type PsBridgeType()
        {
            Type found = null;
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type t;
                try { t = a.GetType("WellingtonBridge.PaintSave"); }
                catch (Exception) { continue; }
                if (t != null) found = t;
            }
            return found;
        }

        public static void Cmd_paintsaved(string[] args, string[] lines, string outPath)
        {
            try
            {
                StringBuilder b = new StringBuilder("{\"ok\":true");
                Type ps = PsBridgeType();
                b.Append(",\"bridgeHasPaintSave\":").Append(ps != null ? "true" : "false");
                if (ps != null)
                    b.Append(",\"bridge\":").Append((string)ps.GetMethod("Report", BindingFlags.Public | BindingFlags.Static).Invoke(null, null));
                else
                    b.Append(",\"note\":").Append(Q("the bridge in the game has no saved paint: run build_mod.py and restart the game"));

                // the entry the map or city in memory holds (read from its file, or put there by the last save)
                SimulationManager sm = SimulationManager.instance;
                byte[] entry = null;
                while (!Monitor.TryEnter(sm.m_serializableDataStorage, SimulationManager.SYNCHRONIZE_TIMEOUT)) { }
                try { sm.m_serializableDataStorage.TryGetValue(PsDataId, out entry); }
                finally { Monitor.Exit(sm.m_serializableDataStorage); }
                b.Append(",\"entryBytes\":").Append(entry == null ? "null" : entry.Length.ToString(Inv));

                // the paint in the game now, and what a save would write
                TerrainManager.SurfaceCell[] surf = TerrainManager.instance.RawSurface;
                b.Append(",\"paintedNow\":{");
                for (int k = 0; k < PtSurfaces.Length; k++)
                {
                    int count = 0;
                    for (int at = 0; at < surf.Length; at++) if (PtGetSurf(ref surf[at], PtSurfaces[k]) != 0) count++;
                    b.Append(k > 0 ? "," : "").Append(Q(PtSurfaces[k])).Append(":").Append(count);
                }
                b.Append("}");
                if (ps != null)
                {
                    int[] counts = new int[6];
                    byte[] data = (byte[])ps.GetMethod("Encode", BindingFlags.Public | BindingFlags.Static).Invoke(null, new object[] { surf, counts });
                    b.Append(",\"wouldSaveBytes\":").Append(data == null ? 0 : data.Length);
                }
                b.Append(",").Append(PtLayerJson());
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
