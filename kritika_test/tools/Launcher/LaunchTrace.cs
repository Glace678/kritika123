// 【模块职责】启动过程追踪。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Diagnostics;
using System.Collections.Generic;
using System.Globalization;
using System.Security.Cryptography;
using System.Drawing;
using System.IO;
using System.Net.Sockets;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;
using System.Xml;

namespace KritikaOfflineLauncher
{
internal sealed class LaunchTrace : IDisposable
{
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly StreamWriter writer;
    public LaunchTrace(string path)
    {
        if (path != null)
        {
            writer = new StreamWriter(
                new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read), Encoding.ASCII);
        }
    }
    public long Milliseconds
    {
        get {
            return clock.ElapsedMilliseconds;
        }
    }
    public void Mark(string stage, long data)
    {
        if (writer == null)
        {
            return;
        }

        // The public schema permits only internal stage IDs and integers, not paths or log content.
        writer.WriteLine("{0},{1},{2}", Milliseconds, stage, data);
        writer.Flush();
    }
    public void Mark(string stage)
    {
        Mark(stage, 0);
    }
    public void Status(SplashForm form, string text)
    {
        if (form != null && !form.IsDisposed)
        {
            form.SetStatus(string.Format("{0}（{1:F1} 秒）", text, Milliseconds / 1000.0));
        }
    }
    public void Dispose()
    {
        if (writer != null)
        {
            writer.Dispose();
        }
    }
}
}
