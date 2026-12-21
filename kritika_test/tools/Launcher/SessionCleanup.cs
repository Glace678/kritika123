// 【模块职责】记录会话资源与释放本会话拥有的句柄。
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
    private sealed partial class LaunchSession
    {

        private void UpdateTemperature(ref int priorThermal)
        {
            int temperature = thermal.Level;
            if (temperature != priorThermal)
            {
                trace.Mark("acpi_thermal_level", temperature);
                priorThermal = temperature;
                if (temperature == 2 && tray != null)
                {
                    tray.ShowBalloonTip(4500, "温度提示", "检测到 ACPI 热区温度偏高，请留意散热。",
                                        ToolTipIcon.Warning);
                }
            }
        }

        private void SampleVirtualMemory(ref long peakVirtualBytes, ref bool alerted)
        {
            try
            {
                gameProc.Refresh();
                long used = gameProc.VirtualMemorySize64;
                peakVirtualBytes = Math.Max(used, peakVirtualBytes);
                if (used >= 3584L * 1024 * 1024 && !alerted)
                {
                    alerted = true;
                    trace.Mark("address_space_warning", used);
                    if (tray != null)
                    {
                        tray.ShowBalloonTip(5000, "32 位地址空间预警",
                                            "客户端虚拟内存超过 3.5 GiB。建议在安全位置正常退出。",
                                            ToolTipIcon.Warning);
                    }
                }
            }
            catch (InvalidOperationException)
            {
                if (!gameProc.HasExited)
                {
                    throw;
                }
            }
            catch (System.ComponentModel.Win32Exception)
            { /* Monitoring is advisory. */
                FallbackJournal.Observe(FallbackKind.Output);
            }
        }

        private void Cleanup()
        {
            CloseSplash(splash);
            if (governor != null)
            {
                try
                {
                    governor.Dispose();
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Closing);
                }
            }
            thermal.Stop();
            if (warmer != null)
            {
                warmer.Dispose();
            }

            if (tray != null)
            {
                tray.Visible = false;
                tray.ContextMenuStrip.Dispose();
                tray.Dispose();
            }
            if (gameProc != null)
            {
                gameProc.Dispose();
            }

            DeleteSessionFile(sessionConfig);
            DeleteSessionFile(sessionWorldList);
            if (startedServerByMe)
            {
                TryGracefulStopServer(controlJson, serverProc);
            }
            DisposeSessionHandle(consoleOut);
            DisposeSessionHandle(consoleErr);
            DisposeSessionHandle(serverProc);
        }

        private static void DeleteSessionFile(string path)
        {
            if (path == null)
            {
                return;
            }
            try
            {
                File.Delete(path);
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.Closing);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.Closing);
            }
        }

        private static void DisposeSessionHandle(IDisposable handle)
        {
            if (handle == null)
            {
                return;
            }
            try
            {
                handle.Dispose();
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Closing);
            }
        }
    }
}
}
