// prefabfields NAME[|NAME...]
//     The public number and true/false fields of each named building prefab's AI, by reflection
//     (pollution, noise, capacities, outputs, upkeep and the like), for comparing buildings
//     before choosing one. Names are separated by |.
using System;
using System.Reflection;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_prefabfields(string[] args, string[] lines, string outPath)
        {
            try
            {
                string[] names = string.Join(" ", args).Split('|');
                StringBuilder b = new StringBuilder("{\"ok\":true,\"prefabs\":{");
                bool first = true;
                foreach (string raw in names)
                {
                    string name = raw.Trim();
                    if (name.Length == 0) continue;
                    BuildingInfo info = PrefabCollection<BuildingInfo>.FindLoaded(name);
                    if (!first) b.Append(",");
                    first = false;
                    b.Append(Q(name)).Append(":");
                    if (info == null || info.m_buildingAI == null) { b.Append("null"); continue; }
                    b.Append("{\"ai\":" + Q(info.m_buildingAI.GetType().Name));
                    foreach (FieldInfo f in info.m_buildingAI.GetType().GetFields(BindingFlags.Public | BindingFlags.Instance))
                    {
                        Type t = f.FieldType;
                        if (t != typeof(int) && t != typeof(float) && t != typeof(bool) && t != typeof(uint) && t != typeof(byte)) continue;
                        object v = f.GetValue(info.m_buildingAI);
                        b.Append("," + Q(f.Name) + ":" + (t == typeof(bool) ? ((bool)v ? "true" : "false") : Convert.ToString(v, System.Globalization.CultureInfo.InvariantCulture)));
                    }
                    b.Append("}");
                }
                Answer(outPath, b.Append("}}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
