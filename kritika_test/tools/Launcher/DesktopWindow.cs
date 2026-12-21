// 【模块职责】已有客户端窗口与提示栏。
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
internal static partial class Program
{

    private static Process FindRunningGame(string expectedExePath)
    {
        string full = Path.GetFullPath(expectedExePath);
        Process[] list = Process.GetProcessesByName("JFZR");
        Process found = null;
        for (int processIndex = 0; processIndex < list.Length; processIndex++)
        {
            bool matched = false;
            try
            {
                if (found == null && !list[processIndex].HasExited && list[processIndex].Threads.Count > 0)
                {
                    string procPath = list[processIndex].MainModule.FileName;
                    if (string.Equals(Path.GetFullPath(procPath), full, StringComparison.OrdinalIgnoreCase))
                    {
                        found = list[processIndex];
                        matched = true;
                    }
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.ProcessView);
            }
            if (!matched)
            {
                try
                {
                    list[processIndex].Dispose();
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Closing);
                }
            }
        }
        return found;
    }

    private static void FocusProcessWindow(Process proc)
    {
        try
        {
            proc.Refresh();
            IntPtr window = proc.MainWindowHandle;
            if (window != IntPtr.Zero)
            {
                if (NativeMethods.IsIconic(window))
                {
                    NativeMethods.ShowWindow(window, NativeMethods.SW_RESTORE);
                }

                NativeMethods.SetForegroundWindow(window);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Display);
        }
    }

    private static void CloseSplash(SplashForm splash)
    {
        if (splash != null && !splash.IsDisposed)
        {
            try
            {
                splash.Close();
                splash.Dispose();
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Display);
            }
        }
    }

    private static void ShowError(string message)
    {
        MessageBox.Show(message, "疾风之刃 单机版", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
}
