// movenode ID DX DZ [ID DX DZ ...]
//     Moves nodes sideways by so many metres, height kept, as the game does it (NetManager.MoveNode,
//     which carries the segments along). Answers with each node's new position.
using System;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_movenode(string[] args, string[] lines, string outPath)
        {
            if (args.Length == 0 || args.Length % 3 != 0) { Answer(outPath, Fail("movenode takes ID DX DZ, any number of times")); return; }
            SimulationManager.instance.AddAction(delegate
            {
                try
                {
                    NetManager nm = NetManager.instance;
                    StringBuilder b = new StringBuilder("{\"ok\":true,\"nodes\":[");
                    for (int i = 0; i < args.Length; i += 3)
                    {
                        ushort id = ushort.Parse(args[i]);
                        if ((nm.m_nodes.m_buffer[id].m_flags & NetNode.Flags.Created) == 0) throw new Exception("no node " + id);
                        nm.MoveNode(id, nm.m_nodes.m_buffer[id].m_position + new Vector3(P(args[i + 1]), 0f, P(args[i + 2])));
                        Vector3 p = nm.m_nodes.m_buffer[id].m_position;
                        b.Append(i > 0 ? "," : "").Append("{\"id\":").Append(id).Append(",\"pos\":[").Append(F(p.x)).Append(",").Append(F(p.y)).Append(",").Append(F(p.z)).Append("]}");
                    }
                    Answer(outPath, b.Append("]}").ToString());
                }
                catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
            });
        }
    }
}
