// tmpe [NAME [VALUE]]
//     Traffic Manager's gameplay options, by reflection on the static option fields of its
//     GameplayTab_AIGroups and GameplayTab_VehicleBehaviourGroup classes (TM:PE 11.x; each field is a
//     CheckboxOption or SliderOption whose Value property is the setting). Without arguments, lists
//     every option and its value; with NAME, answers that one; with NAME VALUE, sets it (true/false
//     for a checkbox, a number for a slider) the way ticking it in TM:PE's options does. The options
//     are saved with the city. AdvancedAI turns on the advanced vehicle AI, and AltLaneSelectionRatio
//     (0 to 100) is its Dynamic Lane Selection: how readily vehicles change lane to a faster one.
using System;
using System.Collections.Generic;
using System.Reflection;
using System.Text;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static readonly string[] TmpeGroups = { "TrafficManager.State.GameplayTab_AIGroups", "TrafficManager.State.GameplayTab_VehicleBehaviourGroup" };

        static List<FieldInfo> TmpeOptions()
        {
            List<FieldInfo> found = new List<FieldInfo>();
            foreach (Assembly a in AppDomain.CurrentDomain.GetAssemblies())
            {
                if (a.GetName().Name != "TrafficManager") continue;
                foreach (string g in TmpeGroups)
                {
                    Type t = a.GetType(g);
                    if (t == null) continue;
                    foreach (FieldInfo f in t.GetFields(BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Static))
                        if (f.FieldType.GetProperty("Value") != null) found.Add(f);
                }
            }
            return found;
        }

        public static void Cmd_tmpe(string[] args, string[] lines, string outPath)
        {
            try
            {
                List<FieldInfo> opts = TmpeOptions();
                if (opts.Count == 0) { Answer(outPath, Fail("no TrafficManager option groups found")); return; }
                if (args.Length >= 2)
                {
                    FieldInfo f = opts.Find(o => string.Equals(o.Name, args[0], StringComparison.OrdinalIgnoreCase));
                    if (f == null) { Answer(outPath, Fail("no option " + args[0])); return; }
                    object opt = f.GetValue(null);
                    PropertyInfo p = opt.GetType().GetProperty("Value");
                    object was = p.GetValue(opt, null);
                    object v = Convert.ChangeType(args[1], p.PropertyType);
                    SimulationManager.instance.AddAction(delegate
                    {
                        try
                        {
                            p.SetValue(opt, v, null);
                            Answer(outPath, "{\"ok\":true,\"option\":" + Q(f.Name) + ",\"was\":" + Q(Convert.ToString(was)) + ",\"now\":" + Q(Convert.ToString(p.GetValue(opt, null))) + "}");
                        }
                        catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
                    });
                    return;
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"options\":{");
                bool first = true;
                foreach (FieldInfo f in opts)
                {
                    if (args.Length == 1 && !string.Equals(f.Name, args[0], StringComparison.OrdinalIgnoreCase)) continue;
                    object opt = f.GetValue(null);
                    object val = opt == null ? null : opt.GetType().GetProperty("Value").GetValue(opt, null);
                    if (!first) b.Append(",");
                    first = false;
                    b.Append(Q(f.Name) + ":" + Q(Convert.ToString(val)));
                }
                Answer(outPath, b.Append("}}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
