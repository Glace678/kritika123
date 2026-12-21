// 【模块职责】创建配置、启动和观察游戏窗口。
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

        private void PrepareGameConfiguration()
        {
            trace.Mark("server_ports_ready");
            bool ecoVramMounted;
            sessionConfig = profile.CreateSessionConfig(configXml, baseDir, flags, physxHz,
                                                        isRemote ? targetHost : null, serverPorts[2],
                                                        out ecoVramMounted, out sessionWorldList);
            EnsureSafeOptionXml(optionXml, profile, flags, targetFps);
            trace.Mark("display_option_prepared");
            trace.Mark("desktop_refresh_hz", activeHz > 0 ? activeHz : DesktopRefreshRate());
            if (targetFps.HasValue)
            {
                trace.Mark("target_fps_matched_hz", targetFps.Value);
            }

            if (physxHz.HasValue)
            {
                trace.Mark("physx_step_hz", physxHz.Value);
            }

            if (ecoVramMounted)
            {
                trace.Mark("eco_vram_overlay_mounted", 1);
            }

            if (!flags.NoFlipOpt && flags.Profile != LaunchOptions.Baseline)
            {
                bool preferPowerSavingGpu =
                    onBattery || flags.Profile.IndexOf("-cool-", StringComparison.Ordinal) >= 0 ||
                    flags.Profile == "potato-512mb-720p-30fps" || flags.Profile == "handheld-60hz-eco";
                if (NativeMethods.EnsureWin11FlipPreference(gameExe, preferPowerSavingGpu))
                {
                    trace.Mark("win11_flip_opt_ready", preferPowerSavingGpu ? 1 : 2);
                }
            }
            trace.Status(splash, "服务端已就绪，正在启动客户端");
            Application.DoEvents();

        }

        private bool StartGame()
        {
            ProcessStartInfo gamePsi = new ProcessStartInfo();
            gamePsi.FileName = gameExe;
            gamePsi.Arguments = "--config " + (sessionConfig == null ? "systemconfig.xml"
                                                                     : Path.GetFileName(sessionConfig));
            gamePsi.WorkingDirectory = baseDir;
            gamePsi.UseShellExecute = false;
            trace.Mark("client_launch_requested");
            gameProc = Process.Start(gamePsi);
            if (gameProc == null)
            {
                ShowError("无法拉起游戏主程序 JFZR.exe。");
                return false;
            }
            trace.Mark("client_started", gameProc.Id);
            if (flags.Profile != LaunchOptions.Baseline)
            {
                int physCores, logProcs, gameMask, srvMask;
                P9Adapter.QueryCpuTopology(out physCores, out logProcs);
                P9Adapter.ComputeAffinityMasks(physCores, logProcs, out gameMask, out srvMask);
                governor = new FramePacingGovernor(gameProc, startedServerByMe ? serverProc : null,
                                                   onBattery, gameMask, srvMask, trace);
            }
            return true;
        }

        private bool WaitForGameWindow()
        {
            long hideDeadline = trace.Milliseconds + 120000;
            int lastShown = -1;
            bool shown = false;
            while (trace.Milliseconds < hideDeadline && !gameProc.HasExited)
            {
                Application.DoEvents();
                if (VisibleClientWindow(gameProc))
                {
                    trace.Mark("window_visible");
                    shown = true;
                    break;
                }
                int seconds = (int)(trace.Milliseconds / 1000);
                if (seconds != lastShown)
                {
                    lastShown = seconds;
                    trace.Status(splash, "正在加载《疾风之刃》客户端资源");
                }
                Thread.Sleep(75);
            }
            if (!shown && !gameProc.HasExited)
            {
                trace.Mark("window_timeout");
            }

            return shown;
        }

        private void FinishSplash()
        {
            if (warmer != null)
            {
                warmer.Stop(trace);
            }

            CloseSplash(splash);
            splash = null;

            if (!gameProc.HasExited && flags.TracePath == null)
            {
                try
                {
                    tray = CreateTray(baseDir);
                }
                catch (InvalidOperationException)
                {
                    LocalFallbackDiagnostics.trayCreate();
                }
            }

        }

        private int WaitForGameExit(bool shown)
        {
            // Keep only this session's launcher alive to clean up resources it owns.
            long nextSample = 0, peakVirtualBytes = 0;
            bool alerted = false;
            int priorThermal = 0;
            while (!P9Adapter.WaitForExit(gameProc))
            {
                Application.DoEvents();
                if (governor != null)
                {
                    governor.Update(thermal.Level);
                }

                if (trace.Milliseconds < nextSample)
                {
                    continue;
                }

                nextSample = trace.Milliseconds + 1500;
                UpdateTemperature(ref priorThermal);
                SampleVirtualMemory(ref peakVirtualBytes, ref alerted);
            }
            trace.Mark("client_peak_virtual_bytes", peakVirtualBytes);
            int exitCode = gameProc.ExitCode;
            trace.Mark("client_exit", exitCode);
            if (exitCode != 0 || !shown)
            {
                RecordCrashHint(baseDir, exitCode);
                trace.Mark("check_local_crash_record");
            }
            return exitCode;
        }
    }
}
}
