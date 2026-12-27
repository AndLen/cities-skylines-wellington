// Selectable Map Buildings: a small mod for people who play the Wellington maps.
//
// When a new city starts, the game marks every building saved with the map as Original
// (BuildingManager.UpdateData), and in a city the pointer skips those (DefaultTool.
// GetBuildingIgnoreFlags). So a station, harbour or airport that came with the map can't be
// clicked. Nothing in the game clears the mark, and a map can't carry code, so this mod clears it
// when a city loads, for service buildings only. Outside connections (Untouchable), parts of a larger building
// and zoned buildings are left alone. The change is saved with the city, so the mod can go after
// the first save. A building without the mark also pays its normal upkeep.
//
// Built by scripts/build_mod.py --selectable. C# 3, .NET 3.5.
using ICities;
using UnityEngine;

namespace SelectableMapBuildings
{
    public class Mod : LoadingExtensionBase, IUserMod
    {
        public string Name { get { return "Selectable Map Buildings"; } }
        public string Description { get { return "Lets you select stations, harbours, airports and other service buildings that came with a map."; } }

        public override void OnLevelLoaded(LoadMode mode)
        {
            if (mode != LoadMode.NewGame && mode != LoadMode.LoadGame) return;
            SimulationManager.instance.AddAction(delegate { Clear(); });
        }

        static void Clear()
        {
            Building[] all = BuildingManager.instance.m_buildings.m_buffer;
            int n = 0;
            for (int i = 1; i < all.Length; i++)
            {
                Building.Flags f = all[i].m_flags;
                if ((f & Building.Flags.Created) == 0 || (f & Building.Flags.Original) == 0 || (f & Building.Flags.Untouchable) != 0) continue;
                if (all[i].Info == null || all[i].m_parentBuilding != 0) continue;
                ItemClass.Service s = all[i].Info.m_class.m_service;
                if (s == ItemClass.Service.Residential || s == ItemClass.Service.Commercial
                    || s == ItemClass.Service.Industrial || s == ItemClass.Service.Office) continue;
                all[i].m_flags = f & ~Building.Flags.Original;
                n++;
            }
            Debug.Log("Selectable Map Buildings: " + n + " buildings from the map can now be selected");
        }
    }
}
