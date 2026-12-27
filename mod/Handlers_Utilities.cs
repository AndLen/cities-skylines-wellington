// Commands for water, sewage and electricity in a city. See Handlers.cs for how commands arrive.
// scripts/make_utilities.py plans the pipes, pumps, outlets, power plants and power lines and
// sends these, with build (pipes and power lines), service (buildings on the ground), harbour
// mode=shore (buildings at the shore) and harbourremove (undo).
//
//   utilityinfo [text]
//       Every building and network piece of the Water and Electricity services, with every
//       number, flag and prefab reference of its AI (m_waterIntake, m_sewageOutlet,
//       m_electricityProduction, m_useGroundWater, m_maxWaterDistance, m_electricityGrid and so
//       on), its size in cells, placement mode, the DLC it needs and the water location offset.
//       The text, if given, filters on the name.
//
//   utilitynodes ID [ID ...]
//       For each building: whether it is there, its prefab, position, angle, flags, production
//       rate, water source and buffers, and the nodes of its own networks (the pipe stub a pump
//       or outlet makes for itself), walked through m_netNode and m_nextBuildingNode for the
//       building and its sub-buildings: id, prefab, position and how many segments meet there.
//
//   utilityremove
//   s ID | n ID | b ID<tab>prefab   (one a line)
//       Takes away segments and loose nodes, but only water and electricity pieces (ids are
//       reused, so an old id must never take a road away), then buildings still of the prefab
//       named, with their sub-buildings and own pipes. make_utilities.py --undo sends it.
//
//   utilitycheck
//   x z   (one point a line)
//       For each point: what a building there would get, as CommonBuildingAI asks
//       (WaterManager.CheckWater: water, sewage and pollution; ElectricityManager.
//       CheckElectricity), and whether the electricity grid conducts there.
//
// What the game's code says (decompiled Assembly-CSharp; the reasoning is in make_utilities.py):
//   - WaterManager.UpdateGrid gives each 38.25 m cell within 119.125 m of a pipe segment's
//     straight line a conductivity of ((100 - d) / 76.5 + 0.25) * 255; a cell takes water or
//     sewage only at 96 or more (d up to about 90 m), and only from a pipe node within
//     119.125 m (ConductWaterToCells with radius 100). A building gets water when its own cell
//     or the next one towards it has water and the building is within 95 m of that cell's
//     closest pipe segment, both of whose nodes carry water (CheckWaterImpl).
//   - Pressure enters at the facility's own pipe node (Building.m_netNode, made by the
//     building's own paths when it is created), so the pipes must join that stub.
//   - ElectricityManager.UpdateGrid takes conductivity only from buildings: every cell within
//     ElectricityGridRadius of a lot (32 m for zoned and service buildings, 64 m for power
//     plants, m_electricityGrid for a pylon). Power crosses from cell to cell and, through a
//     cell, to any Electricity node in it; power line nodes pass it to the nodes at the other
//     end of their segments. Roads and pipes carry none.
//
// Written for C# 3 and .NET 3.5.

using System;
using System.Collections.Generic;
using System.Text;
using ColossalFramework;
using ColossalFramework.Globalization;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static bool UtService(ItemClass c)
        {
            return c != null && (c.m_service == ItemClass.Service.Water || c.m_service == ItemClass.Service.Electricity);
        }

        // utilityinfo [text]
        public static void Cmd_utilityinfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                string filter = string.Join(" ", args);
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                bool first = true;
                int n = PrefabCollection<BuildingInfo>.LoadedCount();
                for (uint i = 0; i < n; i++)
                {
                    BuildingInfo info = PrefabCollection<BuildingInfo>.GetLoaded(i);
                    if (info == null || info.m_buildingAI == null || !UtService(info.m_class)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    string title = null;
                    try { if (Locale.Exists("BUILDING_TITLE", info.name)) title = Locale.Get("BUILDING_TITLE", info.name); }
                    catch (Exception) { title = null; }
                    if (!first) b.Append(",");
                    first = false;
                    b.Append("{\"name\":").Append(Q(info.name))
                     .Append(",\"title\":").Append(Q(title))
                     .Append(",\"ai\":").Append(Q(info.m_buildingAI.GetType().Name))
                     .Append(",\"service\":").Append(Q(info.m_class.m_service.ToString()))
                     .Append(",\"level\":").Append(Q(info.m_class.m_level.ToString()))
                     .Append(",\"width\":").Append(info.m_cellWidth)
                     .Append(",\"length\":").Append(info.m_cellLength)
                     .Append(",\"placement\":").Append(Q(info.m_placementMode.ToString()))
                     .Append(",\"placementOffset\":").Append(F(info.m_placementOffset))
                     .Append(",\"dlc\":").Append(Q(info.m_requiredExpansion + "/" + info.m_requiredModderPack1 + "/" + info.m_requiredModderPack2))
                     .Append(",\"custom\":").Append(info.m_isCustomContent ? "true" : "false")
                     .Append(",\"paths\":").Append(info.m_paths != null ? info.m_paths.Length : 0)
                     .Append(",\"electricityGridRadius\":").Append(F(info.m_buildingAI.ElectricityGridRadius()))
                     .Append(",\"aiFields\":{");
                    bool f2 = true;
                    ReflectFields(b, info.m_buildingAI, ref f2);
                    b.Append("}}");
                }
                b.Append("],\"nets\":[");
                first = true;
                n = PrefabCollection<NetInfo>.LoadedCount();
                for (uint i = 0; i < n; i++)
                {
                    NetInfo info = PrefabCollection<NetInfo>.GetLoaded(i);
                    if (info == null || !UtService(info.m_class)) continue;
                    if (filter.Length > 0 && info.name.IndexOf(filter, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    if (!first) b.Append(",");
                    first = false;
                    b.Append("{\"name\":").Append(Q(info.name))
                     .Append(",\"ai\":").Append(Q(info.m_netAI != null ? info.m_netAI.GetType().Name : null))
                     .Append(",\"class\":").Append(Q(info.m_class.name))
                     .Append(",\"service\":").Append(Q(info.m_class.m_service.ToString()))
                     .Append(",\"level\":").Append(Q(info.m_class.m_level.ToString()))
                     .Append(",\"layer\":").Append(Q(info.m_class.m_layer.ToString()))
                     .Append(",\"halfWidth\":").Append(F(info.m_halfWidth))
                     .Append(",\"segmentLength\":").Append(F(info.m_segmentLength))
                     .Append(",\"buildHeight\":").Append(F(info.m_buildHeight))
                     .Append(",\"canCollide\":").Append(info.m_canCollide ? "true" : "false")
                     .Append(",\"aiFields\":{");
                    bool f2 = true;
                    if (info.m_netAI != null) ReflectFields(b, info.m_netAI, ref f2);
                    b.Append("}}");
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // utilitynodes ID [ID ...]
        public static void Cmd_utilitynodes(string[] args, string[] lines, string outPath)
        {
            List<ushort> ids = new List<ushort>();
            try { foreach (string a in args) ids.Add(ushort.Parse(a, Inv)); }
            catch (Exception e) { Answer(outPath, Fail("utilitynodes ID [ID ...]: " + e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    BuildingManager bm = BuildingManager.instance;
                    Building[] bb = bm.m_buildings.m_buffer;
                    NetNode[] nb = NetManager.instance.m_nodes.m_buffer;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                    for (int k = 0; k < ids.Count; k++)
                    {
                        ushort id = ids[k];
                        if (k > 0) b.Append(",");
                        b.Append("{\"building\":").Append(id);
                        if (id == 0 || id >= bb.Length || (bb[id].m_flags & Building.Flags.Created) == 0)
                        { b.Append(",\"exists\":false}"); continue; }
                        BuildingInfo info = bb[id].Info;
                        b.Append(",\"exists\":true,\"prefab\":").Append(Q(info != null ? info.name : null))
                         .Append(",\"position\":").Append(V(bb[id].m_position))
                         .Append(",\"angle\":").Append(F(bb[id].m_angle))
                         .Append(",\"flags\":").Append(Q(bb[id].m_flags.ToString()))
                         .Append(",\"productionRate\":").Append(bb[id].m_productionRate)
                         .Append(",\"waterSource\":").Append(bb[id].m_waterSource)
                         .Append(",\"electricityBuffer\":").Append(bb[id].m_electricityBuffer)
                         .Append(",\"waterBuffer\":").Append(bb[id].m_waterBuffer)
                         .Append(",\"sewageBuffer\":").Append(bb[id].m_sewageBuffer)
                         .Append(",\"waterPollution\":").Append(bb[id].m_waterPollution);
                        b.Append(",\"netNodes\":[");
                        bool first = true;
                        int guardB = 0;
                        for (ushort part = id; part != 0 && guardB < 64; part = bb[part].m_subBuilding, guardB++)
                        {
                            int guard = 0;
                            for (ushort nd = bb[part].m_netNode; nd != 0 && guard < 1024; nd = nb[nd].m_nextBuildingNode, guard++)
                            {
                                NetInfo ni = nb[nd].Info;
                                if (!first) b.Append(",");
                                first = false;
                                b.Append("{\"id\":").Append(nd)
                                 .Append(",\"part\":").Append(part)
                                 .Append(",\"prefab\":").Append(Q(ni != null ? ni.name : null))
                                 .Append(",\"service\":").Append(Q(ni != null && ni.m_class != null ? ni.m_class.m_service.ToString() : null))
                                 .Append(",\"pos\":").Append(V(nb[nd].m_position))
                                 .Append(",\"segments\":").Append(nb[nd].CountSegments())
                                 .Append(",\"flags\":").Append(Q(nb[nd].m_flags.ToString()))
                                 .Append("}");
                            }
                        }
                        b.Append("]}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // utilityremove, then lines "s ID", "n ID" and "b ID<tab>prefab": takes away segments and
        // nodes only if they are still water or electricity pieces (the game reuses ids, and a
        // reused id must never take a road away), segments first, then nodes left with none,
        // then buildings that are still the prefab named (with their sub-buildings and own pipes)
        public static void Cmd_utilityremove(string[] args, string[] lines, string outPath)
        {
            List<ushort> ss = new List<ushort>(), ns = new List<ushort>(), bs = new List<ushort>();
            List<string> bnames = new List<string>();
            try
            {
                for (int li = 1; li < lines.Length; li++)
                {
                    string line = lines[li].Trim('\r', '\n');
                    if (line.Trim().Length == 0) continue;
                    string kind = line.Substring(0, 1);
                    string rest = line.Substring(1).Trim();
                    if (kind == "s") ss.Add(ushort.Parse(rest, Inv));
                    else if (kind == "n") ns.Add(ushort.Parse(rest, Inv));
                    else if (kind == "b")
                    {
                        int tab = rest.IndexOf('\t');
                        bs.Add(ushort.Parse(tab >= 0 ? rest.Substring(0, tab) : rest, Inv));
                        bnames.Add(tab >= 0 ? rest.Substring(tab + 1).Trim() : null);
                    }
                    else throw new ArgumentException("line " + li + ": s ID, n ID or b ID<tab>prefab");
                }
            }
            catch (Exception e) { Answer(outPath, Fail(e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    BuildingManager bm = BuildingManager.instance;
                    Building[] bb = bm.m_buildings.m_buffer;
                    int rs = 0, rn = 0, rb = 0, skipped = 0;
                    foreach (ushort s in ss)
                    {
                        if (s == 0 || (nm.m_segments.m_buffer[s].m_flags & NetSegment.Flags.Created) == 0) continue;
                        NetInfo ni = nm.m_segments.m_buffer[s].Info;
                        if (ni == null || !UtService(ni.m_class)) { skipped++; continue; }
                        nm.ReleaseSegment(s, false);
                        rs++;
                    }
                    foreach (ushort n in ns)
                    {
                        if (n == 0 || (nm.m_nodes.m_buffer[n].m_flags & NetNode.Flags.Created) == 0) continue;
                        NetInfo ni = nm.m_nodes.m_buffer[n].Info;
                        if (ni == null || !UtService(ni.m_class) || nm.m_nodes.m_buffer[n].CountSegments() != 0) { skipped++; continue; }
                        nm.ReleaseNode(n);
                        rn++;
                    }
                    for (int k = 0; k < bs.Count; k++)
                    {
                        ushort id = bs[k];
                        if (id == 0 || id >= bb.Length || (bb[id].m_flags & Building.Flags.Created) == 0) continue;
                        string name = bb[id].Info != null ? bb[id].Info.name : null;
                        if (bnames[k] != null && name != bnames[k]) { skipped++; continue; }
                        List<ushort> chain = new List<ushort>();
                        for (ushort sb = bb[id].m_subBuilding; sb != 0 && chain.Count < 64; sb = bb[sb].m_subBuilding) chain.Add(sb);
                        for (int c = chain.Count - 1; c >= 0; c--)
                            if ((bb[chain[c]].m_flags & Building.Flags.Created) != 0) bm.ReleaseBuilding(chain[c]);
                        bm.ReleaseBuilding(id);
                        rb++;
                    }
                    Answer(outPath, "{\"ok\":true,\"segments\":" + rs + ",\"nodes\":" + rn + ",\"buildings\":" + rb
                        + ",\"skipped\":" + skipped + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // The water and electricity pulses pass over any node whose m_buildIndex is at or past the
        // current frame's 128-frame window (ElectricityManager and WaterManager SimulationStepImpl,
        // and 81 Tiles 2's ExpandedElectricityManager: "m_buildIndex >= (currentFrameIndex &
        // 0xFFFFFF80)"), so a node stamped with a build index ahead of the frame index carries
        // nothing until the frames catch up. The game's tools raise SimulationManager.
        // m_currentBuildIndex by 2 an action from the frame index it starts at; build raised it by
        // one a piece, and tens of thousands of pieces took it far past the frames. BumpBuildIndex
        // raises it only while it is behind the frame index.
        public static void BumpBuildIndex(SimulationManager sm)
        {
            if (sm.m_currentBuildIndex < sm.m_currentFrameIndex) sm.m_currentBuildIndex++;
        }

        // buildindex [fix]
        //     The frame index, the build index, and how many nodes and segments are stamped at or past
        //     the frame window (so pulses pass them over), by service. With fix: those nodes and
        //     segments are stamped 256 frames back from the window, and the build index is set back
        //     to the frame index if it is ahead.
        public static void Cmd_buildindex(string[] args, string[] lines, string outPath)
        {
            bool fix = args.Length > 0 && args[0] == "fix";
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    SimulationManager sm = SimulationManager.instance;
                    NetManager nm = NetManager.instance;
                    uint frame = sm.m_currentFrameIndex;
                    uint window = frame & 0xFFFFFF80u;
                    uint safe = window > 256u ? window - 256u : 0u;
                    uint buildBefore = sm.m_currentBuildIndex;
                    Dictionary<string, int> nodesAhead = new Dictionary<string, int>();
                    int nAhead = 0, sAhead = 0;
                    uint maxNode = 0;
                    NetNode[] nb = nm.m_nodes.m_buffer;
                    for (int i = 1; i < nb.Length; i++)
                    {
                        if ((nb[i].m_flags & NetNode.Flags.Created) == 0) continue;
                        if (nb[i].m_buildIndex > maxNode) maxNode = nb[i].m_buildIndex;
                        if (nb[i].m_buildIndex < window) continue;
                        nAhead++;
                        NetInfo ni = nb[i].Info;
                        string svc = ni != null && ni.m_class != null ? ni.m_class.m_service.ToString() : "?";
                        int c;
                        nodesAhead.TryGetValue(svc, out c);
                        nodesAhead[svc] = c + 1;
                        if (fix) nb[i].m_buildIndex = safe;
                    }
                    NetSegment[] sb = nm.m_segments.m_buffer;
                    for (int i = 1; i < sb.Length; i++)
                    {
                        if ((sb[i].m_flags & NetSegment.Flags.Created) == 0) continue;
                        if (sb[i].m_buildIndex < window) continue;
                        sAhead++;
                        if (fix) sb[i].m_buildIndex = safe;
                    }
                    if (fix && sm.m_currentBuildIndex > frame) sm.m_currentBuildIndex = frame;
                    StringBuilder b = new StringBuilder("{\"ok\":true");
                    b.Append(",\"frame\":").Append(frame).Append(",\"buildIndexBefore\":").Append(buildBefore)
                     .Append(",\"buildIndex\":").Append(sm.m_currentBuildIndex).Append(",\"highestNode\":").Append(maxNode)
                     .Append(",\"nodesAhead\":").Append(nAhead).Append(",\"segmentsAhead\":").Append(sAhead)
                     .Append(",\"fixed\":").Append(fix ? "true" : "false").Append(",\"byService\":{");
                    bool first = true;
                    foreach (KeyValuePair<string, int> kv in nodesAhead)
                    {
                        b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value);
                        first = false;
                    }
                    Answer(outPath, b.Append("}}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // elecprobe [nodeId ...]
        //     The state of the electricity pulse at this frame (81 Tiles 2's ExpandedElectricityManager when
        //     it is there): the frame's place in the 256-frame cycle, the pulse queue, how many nodes the
        //     pulse has reached, the groups left with no charge, and for each node given its group and charge.
        public static void Cmd_elecprobe(string[] args, string[] lines, string outPath)
        {
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    const System.Reflection.BindingFlags F = System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.Static
                        | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic;
                    ElectricityManager em = ElectricityManager.instance;
                    Type et = typeof(ElectricityManager);
                    Func<string, object> fld = n => { var f = et.GetField(n, F); return f == null ? null : f.GetValue(em); };
                    Array groups = null, units = null;
                    foreach (System.Reflection.Assembly asm in AppDomain.CurrentDomain.GetAssemblies())
                    {
                        Type t = asm.GetType("EightyOne2.Patches.ExpandedElectricityManager", false);
                        if (t == null) continue;
                        groups = t.GetProperty("PulseGroups", F).GetValue(null, null) as Array;
                        units = t.GetProperty("PulseUnits", F).GetValue(null, null) as Array;
                    }
                    int gcount = (int)fld("m_pulseGroupCount");
                    int ustart = (int)fld("m_pulseUnitStart"), uend = (int)fld("m_pulseUnitEnd");
                    ushort[] ng = em.m_nodeGroups;
                    NetNode[] nb = NetManager.instance.m_nodes.m_buffer;
                    Func<ushort, ushort> root = g =>
                    {
                        if (groups == null) return g;
                        for (int k = 0; k < 2000; k++)
                        {
                            object o = groups.GetValue(g);
                            ushort m = (ushort)o.GetType().GetField("m_mergeIndex", F).GetValue(o);
                            if (m == ushort.MaxValue) return g;
                            g = m;
                        }
                        return g;
                    };
                    Func<ushort, string, uint> gval = (g, n) =>
                    {
                        object o = groups.GetValue(g);
                        return (uint)o.GetType().GetField(n, F).GetValue(o);
                    };
                    int reached = 0, elecNodes = 0, elecReached = 0, elecFlag = 0, roadReached = 0;
                    for (int i = 1; i < nb.Length && i < ng.Length; i++)
                    {
                        if (nb[i].m_flags == NetNode.Flags.None) continue;
                        NetInfo ni = nb[i].Info;
                        bool el = ni != null && ni.m_class.m_service == ItemClass.Service.Electricity;
                        if (el) { elecNodes++; if ((nb[i].m_flags & NetNode.Flags.Electricity) != 0) elecFlag++; }
                        if (ng[i] == ushort.MaxValue) continue;
                        reached++;
                        if (el) elecReached++; else roadReached++;
                    }
                    int roots = 0, rootsDry = 0; long rootCharge = 0;
                    if (groups != null)
                        for (int g = 0; g < gcount; g++)
                        {
                            object o = groups.GetValue(g);
                            if ((ushort)o.GetType().GetField("m_mergeIndex", F).GetValue(o) != ushort.MaxValue) continue;
                            roots++;
                            uint c = gval((ushort)g, "m_curCharge");
                            rootCharge += c;
                            if (c == 0) rootsDry++;
                        }
                    int qlen = units == null ? 32768 : units.Length;
                    StringBuilder b = new StringBuilder("{\"ok\":true");
                    SimulationManager sim = SimulationManager.instance;
                    b.Append(",\"frameIndex\":").Append(sim.m_currentFrameIndex).Append(",\"tick\":").Append(sim.m_currentTickIndex)
                     .Append(",\"paused\":").Append(sim.SimulationPaused ? "true" : "false")
                     .Append(",\"forcedPause\":").Append(sim.ForcedSimulationPaused ? "true" : "false")
                     .Append(",\"speed\":").Append(sim.SelectedSimulationSpeed).Append(",\"finalSpeed\":").Append(sim.FinalSimulationSpeed)
                     .Append(",\"loadingComplete\":").Append(Singleton<LoadingManager>.instance.m_loadingComplete ? "true" : "false");
                    b.Append(",\"frame\":").Append(SimulationManager.instance.m_currentFrameIndex & 0xFF)
                     .Append(",\"expanded\":").Append(groups != null ? "true" : "false")
                     .Append(",\"groups\":").Append(gcount).Append(",\"roots\":").Append(roots)
                     .Append(",\"rootsDry\":").Append(rootsDry).Append(",\"rootCharge\":").Append(rootCharge)
                     .Append(",\"unitStart\":").Append(ustart).Append(",\"unitEnd\":").Append(uend)
                     .Append(",\"pending\":").Append(((uend - ustart) % qlen + qlen) % qlen)
                     .Append(",\"processedCells\":").Append(fld("m_processedCells"))
                     .Append(",\"conductiveCells\":").Append(fld("m_conductiveCells"))
                     .Append(",\"canContinue\":").Append(((bool)fld("m_canContinue")) ? "true" : "false")
                     .Append(",\"nodesReached\":").Append(reached).Append(",\"elecNodes\":").Append(elecNodes)
                     .Append(",\"elecReached\":").Append(elecReached).Append(",\"elecFlagged\":").Append(elecFlag)
                     .Append(",\"otherReached\":").Append(roadReached).Append(",\"nodes\":[");
                    for (int a = 0; a < args.Length; a++)
                    {
                        int id;
                        if (!int.TryParse(args[a], out id) || id <= 0 || id >= nb.Length) continue;
                        ushort g = ng[id];
                        b.Append(a == 0 ? "" : ",").Append("{\"id\":").Append(id).Append(",\"flags\":").Append(Q(nb[id].m_flags.ToString()))
                         .Append(",\"buildIndex\":").Append(nb[id].m_buildIndex).Append(",\"group\":").Append(g == ushort.MaxValue ? -1 : g);
                        if (g != ushort.MaxValue && groups != null)
                        {
                            ushort r = root(g);
                            b.Append(",\"root\":").Append(r).Append(",\"charge\":").Append(gval(r, "m_curCharge"));
                        }
                        b.Append("}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        // pausepanels
        //     The panels that stop the simulation with ForcedSimulationPaused (the pause menu, the bailout
        //     offer, the milestone and park panels, Chirper's options), whether each is showing, and the cash.
        public static void Cmd_pausepanels(string[] args, string[] lines, string outPath)
        {
            try
            {
                // "pausepanels reject" declines a bailout offer on screen, as its Reject button does
                // (EconomyManager.RejectBailout: no money moves and the bailout count stays as it was).
                if (args.Length > 0 && args[0] == "reject" && ColossalFramework.UI.UIView.library.Get("BailoutPanel") != null
                    && ColossalFramework.UI.UIView.library.Get("BailoutPanel").isVisible)
                    ColossalFramework.UI.UIView.library.Hide("BailoutPanel", 0);
                // "pausepanels close" closes a mod's notice on top (AlgernonCommons.Notification, modal) and
                // the milestone panel a new city opens with Unlock All. The panel's own Hide clears the
                // forced pause and pops its modal, so the notice above it is popped first.
                string closed = "";
                if (args.Length > 0 && args[0] == "close")
                {
                    for (int guard = 0; guard < 4 && ColossalFramework.UI.UIView.HasModalInput(); guard++)
                    {
                        ColossalFramework.UI.UIComponent m = ColossalFramework.UI.UIView.GetModalComponent();
                        if (m == null || !m.name.StartsWith("AlgernonCommons")) break;
                        ColossalFramework.UI.UIView.PopModal();
                        m.Hide();
                        UnityEngine.Object.Destroy(m.gameObject);
                        closed += (closed.Length > 0 ? "," : "") + Q(m.name);
                    }
                    foreach (UnlockingPanel up in UnityEngine.Object.FindObjectsOfType<UnlockingPanel>())
                    {
                        ColossalFramework.UI.UIComponent c = up.GetComponent<ColossalFramework.UI.UIComponent>();
                        if (c != null && c.isVisible) { up.Hide(); closed += (closed.Length > 0 ? "," : "") + Q("UnlockingPanel"); }
                    }
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"forcedPause\":");
                b.Append(SimulationManager.instance.ForcedSimulationPaused ? "true" : "false")
                 .Append(",\"cash\":").Append(EconomyManager.instance.LastCashAmount)
                 .Append(",\"closed\":[").Append(closed).Append("]");
                System.Reflection.FieldInfo bs = typeof(EconomyManager).GetField("m_bailoutShowing",
                    System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
                if (bs != null) b.Append(",\"bailoutShowing\":").Append((bool)bs.GetValue(EconomyManager.instance) ? "true" : "false");
                foreach (string lib in new string[] { "BailoutPanel", "PauseMenu" })
                {
                    ColossalFramework.UI.UIComponent lc = null;
                    try { lc = ColossalFramework.UI.UIView.library.Get(lib); } catch (Exception) { }
                    b.Append(",\"lib").Append(lib).Append("\":").Append(lc == null ? "null" : (lc.isVisible ? "true" : "false"));
                }
                if (ColossalFramework.UI.UIView.HasModalInput())
                {
                    ColossalFramework.UI.UIComponent m = ColossalFramework.UI.UIView.GetModalComponent();
                    b.Append(",\"modal\":").Append(Q(m == null ? "?" : m.name));
                }
                b.Append(",\"panels\":{");
                Type[] types = { typeof(PauseMenu), typeof(BailoutPanel), typeof(UnlockingPanel), typeof(ChirpOptionsPanel), typeof(ParkAreaUnlockingPanel) };
                bool first = true;
                foreach (Type t in types)
                    foreach (UnityEngine.Object o in UnityEngine.Object.FindObjectsOfType(t))
                    {
                        MonoBehaviour mb = o as MonoBehaviour;
                        ColossalFramework.UI.UIComponent c = mb == null ? null : mb.GetComponent<ColossalFramework.UI.UIComponent>();
                        b.Append(first ? "" : ",").Append(Q(t.Name + ":" + o.name)).Append(":").Append(c == null ? "null" : (c.isVisible ? "true" : "false"));
                        first = false;
                    }
                Answer(outPath, b.Append("}}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // problems [KIND]
        //     How many buildings show each problem icon (Notification.Problem1 and Problem2 flags on
        //     Building.m_problems), and how many of those are major (the red icon). With KIND (a flag name such
        //     as Death), also where the buildings with it are: [x, z, id], up to 200; abandoned lists the
        //     abandoned, burned and collapsed ones with their prefab. Those are counted with the problem
        //     icons they still show, the reason the game gave up on them.
        public static void Cmd_problems(string[] args, string[] lines, string outPath)
        {
            try
            {
                Dictionary<string, int> all = new Dictionary<string, int>(), major = new Dictionary<string, int>();
                int withAny = 0, total = 0;
                List<string> where = new List<string>();
                int abandoned = 0;
                Dictionary<string, int> reasons = new Dictionary<string, int>();
                Building[] buf = BuildingManager.instance.m_buildings.m_buffer;
                for (int i = 1; i < buf.Length; i++)
                {
                    if ((buf[i].m_flags & Building.Flags.Created) == 0 || buf[i].m_parentBuilding != 0) continue;
                    total++;
                    Notification.ProblemStruct p = buf[i].m_problems;
                    if ((buf[i].m_flags & (Building.Flags.Abandoned | Building.Flags.BurnedDown | Building.Flags.Collapsed)) != 0)
                    {
                        string why = (buf[i].m_flags & Building.Flags.Abandoned) != 0 ? "abandoned"
                                   : (buf[i].m_flags & Building.Flags.BurnedDown) != 0 ? "burned down" : "collapsed";
                        abandoned++;
                        string key = why + ": " + (p.IsNone ? "no problem shown" : (p.m_Problems1.ToString() + (p.m_Problems2 == 0 ? "" : ", " + p.m_Problems2.ToString())));
                        reasons[key] = (reasons.ContainsKey(key) ? reasons[key] : 0) + 1;
                        if (args.Length > 0 && args[0] == "abandoned" && where.Count < 200)
                            where.Add("[" + F(buf[i].m_position.x) + "," + F(buf[i].m_position.z) + "," + i + "," + Q(buf[i].Info == null ? null : buf[i].Info.name)
                                + "," + Q(buf[i].Info == null ? null : buf[i].Info.m_class.m_service.ToString()) + "]");
                    }
                    if (p.IsNone) continue;
                    withAny++;
                    if (args.Length > 0 && where.Count < 200 && (p.m_Problems1.ToString().Contains(args[0]) || p.m_Problems2.ToString().Contains(args[0])))
                        where.Add("[" + F(buf[i].m_position.x) + "," + F(buf[i].m_position.z) + "," + i + "]");
                    bool isMajor = (p.m_Problems1 & (Notification.Problem1.MajorProblem | Notification.Problem1.FatalProblem)) != 0;
                    foreach (Notification.Problem1 f in Enum.GetValues(typeof(Notification.Problem1)))
                    {
                        ulong v = (ulong)f;
                        if (v == 0 || (v & (v - 1)) != 0 || ((ulong)p.m_Problems1 & v) == 0) continue;
                        if (f == Notification.Problem1.MajorProblem || f == Notification.Problem1.FatalProblem) continue;
                        string k = f.ToString();
                        all[k] = (all.ContainsKey(k) ? all[k] : 0) + 1;
                        if (isMajor) major[k] = (major.ContainsKey(k) ? major[k] : 0) + 1;
                    }
                    foreach (Notification.Problem2 f in Enum.GetValues(typeof(Notification.Problem2)))
                    {
                        ulong v = (ulong)f;
                        if (v == 0 || (v & (v - 1)) != 0 || ((ulong)p.m_Problems2 & v) == 0) continue;
                        string k = f.ToString();
                        all[k] = (all.ContainsKey(k) ? all[k] : 0) + 1;
                        if (isMajor) major[k] = (major.ContainsKey(k) ? major[k] : 0) + 1;
                    }
                }
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":" + total + ",\"withProblems\":" + withAny + ",\"problems\":{");
                bool first = true;
                foreach (KeyValuePair<string, int> kv in all)
                {
                    b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":{\"all\":").Append(kv.Value)
                     .Append(",\"major\":").Append(major.ContainsKey(kv.Key) ? major[kv.Key] : 0).Append("}");
                    first = false;
                }
                b.Append("},\"abandoned\":").Append(abandoned).Append(",\"abandonedShowing\":{");
                first = true;
                foreach (KeyValuePair<string, int> kv in reasons) { b.Append(first ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value); first = false; }
                b.Append("}");
                if (args.Length > 0) b.Append(",\"where\":[").Append(string.Join(",", where.ToArray())).Append("]");
                Answer(outPath, b.Append("}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // buildingstate ID [ID ...]
        //     For each building: its prefab, flags, production rate, its own vehicles (as the ones it
        //     sends out, e.g. hearses, by their transfer reason), m_customBuffer1/2 (a cemetery's or
        //     landfill's fill) and the AI's own capacity text where it has one.
        public static void Cmd_buildingstate(string[] args, string[] lines, string outPath)
        {
            try
            {
                BuildingManager bm = BuildingManager.instance;
                VehicleManager vm = VehicleManager.instance;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"buildings\":[");
                bool first = true;
                foreach (string a in args)
                {
                    ushort id;
                    if (!ushort.TryParse(a, out id)) continue;
                    Building bd = bm.m_buildings.m_buffer[id];
                    Dictionary<string, int> own = new Dictionary<string, int>();
                    ushort v = bd.m_ownVehicles; int n = 0;
                    while (v != 0 && n < 16384)
                    {
                        string k = ((TransferManager.TransferReason)vm.m_vehicles.m_buffer[v].m_transferType).ToString();
                        own[k] = (own.ContainsKey(k) ? own[k] : 0) + 1;
                        v = vm.m_vehicles.m_buffer[v].m_nextOwnVehicle; n++;
                    }
                    BuildingInfo info = bd.Info;
                    b.Append(first ? "" : ",").Append("{\"id\":").Append(id).Append(",\"name\":").Append(Q(info == null ? null : info.name))
                     .Append(",\"x\":").Append(F(bd.m_position.x)).Append(",\"y\":").Append(F(bd.m_position.y)).Append(",\"z\":").Append(F(bd.m_position.z))
                     .Append(",\"angle\":").Append(F(bd.m_angle)).Append(",\"cells\":[").Append(bd.Width).Append(",").Append(bd.Length).Append("]")
                     .Append(",\"flags\":").Append(Q(bd.m_flags.ToString())).Append(",\"production\":").Append(bd.m_productionRate)
                     .Append(",\"custom1\":").Append(bd.m_customBuffer1).Append(",\"custom2\":").Append(bd.m_customBuffer2)
                     .Append(",\"problems\":").Append(Q(bd.m_problems.m_Problems1.ToString() + "|" + bd.m_problems.m_Problems2.ToString()))
                     .Append(",\"vehicles\":{");
                    bool f2 = true;
                    foreach (KeyValuePair<string, int> kv in own) { b.Append(f2 ? "" : ",").Append(Q(kv.Key)).Append(":").Append(kv.Value); f2 = false; }
                    b.Append("}");
                    if (info != null && info.m_buildingAI != null)
                    {
                        string t = null;
                        try { t = info.m_buildingAI.GetLocalizedStats(id, ref bm.m_buildings.m_buffer[id]); } catch (Exception) { }
                        b.Append(",\"stats\":").Append(Q(t));
                    }
                    b.Append("}");
                    first = false;
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // utilitystats
        //     The whole city's capacity and use of electricity (kW as the game shows them), water and
        //     sewage (m3 a week), from district 0 (District.GetElectricityCapacity and the rest).
        public static void Cmd_utilitystats(string[] args, string[] lines, string outPath)
        {
            try
            {
                District d = DistrictManager.instance.m_districts.m_buffer[0];
                Answer(outPath, "{\"ok\":true,\"electricityCapacity\":" + d.GetElectricityCapacity()
                    + ",\"electricityConsumption\":" + d.GetElectricityConsumption()
                    + ",\"waterCapacity\":" + d.GetWaterCapacity() + ",\"waterConsumption\":" + d.GetWaterConsumption()
                    + ",\"sewageCapacity\":" + d.GetSewageCapacity() + ",\"sewageAccumulation\":" + d.GetSewageAccumulation()
                    + ",\"population\":" + d.m_populationData.m_finalCount + "}");
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        // utilitycheck, then "x z" lines
        public static void Cmd_utilitycheck(string[] args, string[] lines, string outPath)
        {
            List<Vector3> pts = new List<Vector3>();
            try
            {
                for (int li = 1; li < lines.Length; li++)
                {
                    string line = lines[li].Trim();
                    if (line.Length == 0) continue;
                    string[] p = line.Split(new char[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    float x = P(p[0]), z = P(p[1]);
                    pts.Add(new Vector3(x, Ground(x, z), z));
                }
            }
            catch (Exception e) { Answer(outPath, Fail("utilitycheck, then x z lines: " + e.Message)); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    WaterManager wm = WaterManager.instance;
                    ElectricityManager em = ElectricityManager.instance;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"points\":[");
                    int water = 0, sewage = 0, power = 0;
                    for (int k = 0; k < pts.Count; k++)
                    {
                        bool w, s, e; byte pol;
                        wm.CheckWater(pts[k], out w, out s, out pol);
                        em.CheckElectricity(pts[k], out e);
                        bool cond = em.CheckConductivity(pts[k]);
                        if (w) water++;
                        if (s) sewage++;
                        if (e) power++;
                        if (k > 0) b.Append(",");
                        b.Append("[").Append(w ? 1 : 0).Append(",").Append(s ? 1 : 0).Append(",").Append(e ? 1 : 0)
                         .Append(",").Append(cond ? 1 : 0).Append(",").Append(pol).Append("]");
                    }
                    b.Append("],\"fields\":[\"water\",\"sewage\",\"electricity\",\"conducts\",\"waterPollution\"]")
                     .Append(",\"count\":").Append(pts.Count).Append(",\"water\":").Append(water)
                     .Append(",\"sewage\":").Append(sewage).Append(",\"electricity\":").Append(power).Append("}");
                    Answer(outPath, b.ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
