// 【模块职责】前后台帧节奏和计时器生命周期。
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
internal sealed class FramePacingGovernor : IDisposable
{
    private readonly Process gameProc;
    private readonly bool battery;
    private readonly int gameMask;
    private readonly LaunchTrace trace;
    private bool timer1msActive;
    private bool ntTimerActive;
    private int lastState = -1; // -1=init, 1=foreground, 0=background
    private int lastThermal = -1;

    public FramePacingGovernor(Process game, Process server, bool onBattery, int gMask, int sMask,
                               LaunchTrace log)
    {
        gameProc = game;
        battery = onBattery;
        gameMask = gMask;
        trace = log;
        if (server != null && sMask != 0)
        {
            try
            {
                if (!server.HasExited)
                {
                    server.ProcessorAffinity = new IntPtr(sMask);
                    if (trace != null)
                    {
                        trace.Mark("affinity_mask_server", sMask);
                    }
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Scheduling);
            }
        }
        if (gameProc != null && gameMask != 0)
        {
            try
            {
                if (!gameProc.HasExited)
                {
                    gameProc.ProcessorAffinity = new IntPtr(gameMask);
                    if (trace != null)
                    {
                        trace.Mark("affinity_mask_game", gameMask);
                    }
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Scheduling);
            }
        }
        ApplyState(true, 0);
    }

    public void Update(int thermalLevel)
    {
        if (gameProc == null)
        {
            return;
        }

        try
        {
            if (gameProc.HasExited)
            {
                return;
            }

            IntPtr fg = NativeMethods.GetForegroundWindow();
            uint fgPid = 0;
            if (fg != IntPtr.Zero)
            {
                NativeMethods.GetWindowThreadProcessId(fg, out fgPid);
            }

            IntPtr mainWnd = gameProc.MainWindowHandle;
            bool iconic = mainWnd != IntPtr.Zero && NativeMethods.IsIconic(mainWnd);
            // While window handle isn't created yet (initial loading), treat as foreground for fast startup
            // & stable pacing.
            bool isFg = (mainWnd == IntPtr.Zero) || (fgPid == (uint)gameProc.Id && !iconic);
            int want = isFg ? 1 : 0;
            if (want != lastState || (isFg && thermalLevel != lastThermal))
            {
                ApplyState(isFg, thermalLevel);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Scheduling);
        }
    }

    private void ApplyState(bool foreground, int thermalLevel)
    {
        lastState = foreground ? 1 : 0;
        lastThermal = thermalLevel;
        if (foreground)
        {
            AcquireHighResTimer();
        }
        else
        {
            ReleaseHighResTimer();
        }

        if (gameProc == null)
        {
            return;
        }
        try
        {
            if (gameProc.HasExited)
            {
                return;
            }
            if (foreground)
            {
                ApplyForegroundPolicy(thermalLevel);
            }
            else
            {
                ApplyBackgroundPolicy();
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Scheduling);
        }
    }

    private void ApplyForegroundPolicy(int thermalLevel)
    {
        bool ecoOff = NativeMethods.TrySetPowerThrottling(gameProc.Handle, false);
        NativeMethods.TrySetMemoryPriority(gameProc.Handle,
                                           NativeMethods.MEMORY_PRIORITY_NORMAL);
        gameProc.PriorityBoostEnabled = true;
        gameProc.PriorityClass = (battery || thermalLevel >= 2)
                                     ? ProcessPriorityClass.AboveNormal
                                     : ProcessPriorityClass.High;
        if (gameMask != 0)
        {
            gameProc.ProcessorAffinity = new IntPtr(gameMask);
        }

        if (trace != null)
        {
            trace.Mark("fg_eco_qos_disabled", ecoOff ? 1 : 0);
        }
    }

    private void ApplyBackgroundPolicy()
    {
        NativeMethods.TrySetPowerThrottling(gameProc.Handle, true);
        NativeMethods.TrySetMemoryPriority(gameProc.Handle,
                                           NativeMethods.MEMORY_PRIORITY_VERY_LOW);
        gameProc.PriorityClass = ProcessPriorityClass.BelowNormal;
        if (trace != null)
        {
            trace.Mark("bg_eco_qos_enabled", 1);
        }
    }

    private void AcquireHighResTimer()
    {
        if (!timer1msActive)
        {
            try
            {
                if (NativeMethods.timeBeginPeriod(1) == 0)
                {
                    timer1msActive = true;
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Clock);
            }
        }
        if (!ntTimerActive)
        {
            try
            {
                uint actual = 0;
                // Request 0.5 ms (5000 x 100ns) timer resolution to keep DX9 Sleep(1) frame pacing
                // razor-flat for 1% Low.
                if (NativeMethods.NtSetTimerResolution(5000, true, out actual) == 0)
                {
                    ntTimerActive = true;
                    if (trace != null)
                    {
                        trace.Mark("timer_resolution_100ns", actual);
                    }
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Clock);
            }
        }
    }

    private void ReleaseHighResTimer()
    {
        if (ntTimerActive)
        {
            ntTimerActive = false;
            try
            {
                uint actual;
                NativeMethods.NtSetTimerResolution(5000, false, out actual);
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Clock);
            }
        }
        if (timer1msActive)
        {
            timer1msActive = false;
            try
            {
                NativeMethods.timeEndPeriod(1);
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Clock);
            }
        }
    }

    public void Dispose()
    {
        ReleaseHighResTimer();
    }
}
}
