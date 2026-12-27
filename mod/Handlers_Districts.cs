// districtinfo [X Z ...]
//     (with points: the district and park area at each)
//     The district grid's size (81 Tiles 2 widens it from 512) and the districts and park areas
//     there are, with their names.
// district district|park NAME [TYPE]
//     X1 Z1 X2 Z2 R           (one stroke a line)
//     Makes the named district, or park area of TYPE (Generic, PedestrianZone, ...), or finds the
//     one of that name, and paints each stroke into it with the District tool's own brush
//     (DistrictTool.ApplyBrush, which 81 Tiles 2 patches for its grid), as if dragged from X1 Z1 to
//     X2 Z2 with a brush R metres across. A stroke paints over what was there.
// districtclear district|park NAME
//     Paints the named one out (its cells to no district) and releases it.
// Added on 13 December 2026 when the user asked for the suburbs as districts and the parks as areas.
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        static byte FindArea(bool park, string name)
        {
            DistrictManager dm = DistrictManager.instance;
            int n = park ? dm.m_parks.m_buffer.Length : dm.m_districts.m_buffer.Length;
            for (int i = 1; i < n; i++)
            {
                bool made = park ? (dm.m_parks.m_buffer[i].m_flags & DistrictPark.Flags.Created) != 0
                                 : (dm.m_districts.m_buffer[i].m_flags & District.Flags.Created) != 0;
                if (made && (park ? dm.GetParkName(i) : dm.GetDistrictName(i)) == name) return (byte)i;
            }
            return 0;
        }

        public static void Cmd_districtinfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                DistrictManager dm = DistrictManager.instance;
                StringBuilder b = new StringBuilder("{\"ok\":true,\"districtGrid\":" + dm.m_districtGrid.Length + ",\"parkGrid\":" + dm.m_parkGrid.Length + ",\"districts\":[");
                bool first = true;
                for (int i = 1; i < dm.m_districts.m_buffer.Length; i++)
                    if ((dm.m_districts.m_buffer[i].m_flags & District.Flags.Created) != 0)
                    {
                        b.Append((first ? "" : ",") + "[" + i + "," + Q(dm.GetDistrictName(i)) + "," + dm.m_districts.m_buffer[i].m_totalAlpha + "]");
                        first = false;
                    }
                b.Append("],\"parks\":[");
                first = true;
                for (int i = 1; i < dm.m_parks.m_buffer.Length; i++)
                    if ((dm.m_parks.m_buffer[i].m_flags & DistrictPark.Flags.Created) != 0)
                    {
                        b.Append((first ? "" : ",") + "[" + i + "," + Q(dm.GetParkName(i)) + "," + Q(dm.m_parks.m_buffer[i].m_parkType.ToString()) + "," + dm.m_parks.m_buffer[i].m_totalAlpha + "]");
                        first = false;
                    }
                b.Append("],\"at\":[");
                for (int i = 0; i + 1 < args.Length; i += 2)
                {
                    Vector3 p = new Vector3(float.Parse(args[i], CultureInfo.InvariantCulture), 0, float.Parse(args[i + 1], CultureInfo.InvariantCulture));
                    b.Append((i > 0 ? "," : "") + "[" + dm.SampleDistrict(p) + "," + dm.SamplePark(p) + "]");
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }

        public static void Cmd_district(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 2 || (args[0] != "district" && args[0] != "park")) { Answer(outPath, Fail("district takes district|park NAME [TYPE], then strokes")); return; }
            bool park = args[0] == "park";
            DistrictPark.ParkType type = DistrictPark.ParkType.Generic;
            List<string> words = new List<string>(args);
            words.RemoveAt(0);
            if (park && words.Count > 1)
            {
                try { type = (DistrictPark.ParkType)Enum.Parse(typeof(DistrictPark.ParkType), words[words.Count - 1]); words.RemoveAt(words.Count - 1); }
                catch { }
            }
            string name = string.Join(" ", words.ToArray());
            List<float[]> strokes = new List<float[]>();
            for (int i = 1; i < lines.Length; i++)
            {
                string[] f = lines[i].Trim().Split(' ');
                if (f.Length < 5) continue;
                float[] s = new float[5];
                for (int k = 0; k < 5; k++) s[k] = float.Parse(f[k], CultureInfo.InvariantCulture);
                strokes.Add(s);
            }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    DistrictManager dm = DistrictManager.instance;
                    byte id = FindArea(park, name);
                    bool made = false;
                    if (id == 0)
                    {
                        bool ok = park ? dm.CreatePark(out id, type, DistrictPark.ParkLevel.None) : dm.CreateDistrict(out id);
                        if (!ok) { Answer(outPath, Fail("the game has no room for another " + (park ? "park area" : "district"))); return; }
                        made = true;
                    }
                    DistrictTool.Layer layer = park ? DistrictTool.Layer.Parks : DistrictTool.Layer.Districts;
                    foreach (float[] s in strokes)
                        DistrictTool.ApplyBrush(layer, id, s[4] * 0.5f, new Vector3(s[0], 0, s[1]), new Vector3(s[2], 0, s[3]));
                    if (made)
                    {
                        IEnumerator<bool> rename = park ? dm.SetParkName(id, name) : dm.SetDistrictName(id, name);
                        while (rename.MoveNext()) { }
                    }
                    if (park) dm.m_parks.m_buffer[id].m_parkType = type;
                    Answer(outPath, "{\"ok\":true,\"id\":" + id + ",\"made\":" + (made ? "true" : "false") + ",\"strokes\":" + strokes.Count
                        + ",\"alpha\":" + (park ? dm.m_parks.m_buffer[id].m_totalAlpha : dm.m_districts.m_buffer[id].m_totalAlpha) + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }

        public static void Cmd_districtclear(string[] args, string[] lines, string outPath)
        {
            if (args.Length < 2) { Answer(outPath, Fail("districtclear takes district|park NAME")); return; }
            bool park = args[0] == "park";
            string name = string.Join(" ", args, 1, args.Length - 1);
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    DistrictManager dm = DistrictManager.instance;
                    byte id = FindArea(park, name);
                    if (id == 0) { Answer(outPath, Fail("no " + args[0] + " " + name)); return; }
                    DistrictManager.Cell[] grid = park ? dm.m_parkGrid : dm.m_districtGrid;
                    int res = (int)Math.Round(Math.Sqrt(grid.Length));
                    int cells = 0;
                    for (int z = 0; z < res; z++)
                        for (int x = 0; x < res; x++)
                        {
                            DistrictManager.Cell c = grid[z * res + x];
                            if (c.m_district1 == id || c.m_district2 == id || c.m_district3 == id || c.m_district4 == id)
                            {
                                Vector3 p = new Vector3((x - res * 0.5f + 0.5f) * 19.2f, 0, (z - res * 0.5f + 0.5f) * 19.2f);
                                DistrictTool.ApplyBrush(park ? DistrictTool.Layer.Parks : DistrictTool.Layer.Districts, 0, 12f, p, p);
                                cells++;
                            }
                        }
                    if (park) dm.ReleasePark(id); else dm.ReleaseDistrict(id);
                    Answer(outPath, "{\"ok\":true,\"id\":" + id + ",\"cells\":" + cells + "}");
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
