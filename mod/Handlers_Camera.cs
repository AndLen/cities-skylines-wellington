// camerainfo   what the camera holds now: the CameraController the shot command moves (position,
//              target, size, angle, whether it is enabled and unlimited, its free mode), the
//              main Unity camera's own place, and every CameraController in the scene. Written on
//              10 December 2026 to trace survey shots that all showed the sea's edge.
//
// Written for C# 3 and .NET 3.5, like the rest of the handlers.

using System;
using System.Text;
using UnityEngine;

namespace WellingtonHandlers
{
    public static partial class Handlers
    {
        public static void Cmd_camerainfo(string[] args, string[] lines, string outPath)
        {
            try
            {
                StringBuilder b = new StringBuilder("{\"ok\":true");
                CameraController cc = ToolsModifierControl.cameraController;
                if (cc != null)
                {
                    b.Append(",\"current\":").Append(V(cc.m_currentPosition))
                     .Append(",\"target\":").Append(V(cc.m_targetPosition))
                     .Append(",\"size\":").Append(F(cc.m_currentSize))
                     .Append(",\"targetSize\":").Append(F(cc.m_targetSize))
                     .Append(",\"angle\":[").Append(F(cc.m_currentAngle.x)).Append(",").Append(F(cc.m_currentAngle.y)).Append("]")
                     .Append(",\"enabled\":").Append(cc.enabled ? "true" : "false")
                     .Append(",\"unlimited\":").Append(cc.m_unlimitedCamera ? "true" : "false")
                     .Append(",\"freeCamera\":").Append(cc.m_freeCamera ? "true" : "false")
                     .Append(",\"maxDistance\":").Append(F(cc.m_maxDistance))
                     .Append(",\"minDistance\":").Append(F(cc.m_minDistance))
                     .Append(",\"object\":").Append(Q(cc.gameObject.name))
                     .Append(",\"transform\":").Append(V(cc.transform.position));
                }
                Camera main = Camera.main;
                if (main != null)
                    b.Append(",\"mainCamera\":").Append(Q(main.name)).Append(",\"mainPos\":").Append(V(main.transform.position))
                     .Append(",\"mainEnabled\":").Append(main.enabled ? "true" : "false");
                b.Append(",\"controllers\":[");
                bool first = true;
                foreach (CameraController c in UnityEngine.Object.FindObjectsOfType<CameraController>())
                {
                    b.Append(first ? "" : ",").Append("{\"object\":").Append(Q(c.gameObject.name))
                     .Append(",\"enabled\":").Append(c.enabled ? "true" : "false")
                     .Append(",\"same\":").Append(c == cc ? "true" : "false")
                     .Append(",\"current\":").Append(V(c.m_currentPosition)).Append("}");
                    first = false;
                }
                b.Append("],\"cameras\":[");
                first = true;
                foreach (Camera c in Camera.allCameras)
                {
                    b.Append(first ? "" : ",").Append("{\"name\":").Append(Q(c.name)).Append(",\"pos\":").Append(V(c.transform.position))
                     .Append(",\"depth\":").Append(F(c.depth)).Append(",\"enabled\":").Append(c.enabled ? "true" : "false").Append("}");
                    first = false;
                }
                Answer(outPath, b.Append("]}").ToString());
            }
            catch (Exception e) { Answer(outPath, Fail(e.ToString())); }
        }
    }
}
