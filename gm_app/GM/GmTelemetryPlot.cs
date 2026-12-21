// 【模块职责】会话遥测曲线绘制。
// 【上游入口与下游输出】窗口事件驱动 Connection 向授权服务 api/ 发请求，结果回传界面。
// 【线程模型与不变量】UI 更新与后台请求分离，旧连接流不能当作当前响应；不写真实存档。
// 【安全修改指南（供人类与轻量 AI 阅读）】改传输约定须用 IsolatedTransport 夹具复核，不连接真实账户。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Net;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Json = System.Collections.Generic.Dictionary<string, object>;

namespace Kritika
{
internal sealed partial class GMApp
{

    sealed class Plot : Control
    {
        readonly List<int> online = new List<int>(), heap = new List<int>();
        public Plot()
        {
            DoubleBuffered = true;
            BackColor = Slate;
        }
        public void Clear()
        {
            online.Clear();
            heap.Clear();
            Invalidate();
        }
        public void Add(int onlineCount, int heapMiB)
        {
            online.Add(onlineCount);
            heap.Add(heapMiB);
            if (online.Count > 40)
            {
                online.RemoveAt(0);
                heap.RemoveAt(0);
            }
            Invalidate();
        }
        protected override void OnPaint(PaintEventArgs paintEvent)
        {
            base.OnPaint(paintEvent);
            int half = Width / 2;
            PaintLine(paintEvent.Graphics, online, 12, half - 24, Mint, "在线角色");
            PaintLine(paintEvent.Graphics, heap, half + 12, half - 24, Color.LightSkyBlue, "JVM 堆 MiB");
        }
        void PaintLine(Graphics graphics, List<int> values, int left, int width, Color color, string text)
        {
            if (values.Count < 1 || width < 1)
            {
                return;
            }

            int max = 1;
            foreach (int value in values)
            {
                max = Math.Max(max, value);
            }

            using (var brush = new SolidBrush(color))

            {
                graphics.DrawString(text + "   " + values[values.Count - 1], Font, brush, left, 9);
            }

            using (var pen = new Pen(color, 2))
            {
                for (int index = 1; index < values.Count; index++)
                {
                    graphics.DrawLine(pen, left + width * (index - 1) / (values.Count - 1),
                                      Height - 13 - values[index - 1] * (Height - 65) / max,
                                      left + width * index / (values.Count - 1),
                                      Height - 13 - values[index] * (Height - 65) / max);
                }
            }
        }
    }
}
}
