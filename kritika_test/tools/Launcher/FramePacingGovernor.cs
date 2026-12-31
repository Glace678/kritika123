// 【模块职责】前后台帧节奏和计时器生命周期。
// 【上游入口与下游输出】按 Program 和 LaunchOptions 读取本机配置，通过档位设定及 Windows 接口启动客户端。
// 【线程模型与不变量】区分启动窗口与后台温控/预热线程；保持默认档位和进程退出清理。
// 【安全修改指南（供人类与轻量 AI 阅读）】修改档位、路径或温控前复测启动参数，并在 Windows 隔离目录验证。
using System;
using System.Diagnostics;
using System.Windows.Forms;

namespace KritikaOfflineLauncher
{
internal sealed class FramePacingGovernor : IDisposable
{
    private readonly Process gameProc;
    private bool battery;
    private readonly int gameMask;
    private readonly LaunchTrace trace;
    private bool timer1msActive;
    private bool ntTimerActive;
    private bool disposed;
    private int lastState = -1; // -1=init, 1=foreground, 0=background
    private int lastThermal = -1;

    public FramePacingGovernor(Process game, Process server, bool onBattery, int gMask, int sMask,
                               LaunchTrace log)
    {
        gameProc = game;
        battery = onBattery;
        gameMask = gMask;
        trace = log;
        SetAffinity(server, sMask, "affinity_mask_server");
        SetAffinity(gameProc, gameMask, "affinity_mask_game");
        ApplyState(true, 0);
    }

    private void SetAffinity(Process process, int mask, string traceLabel)
    {
        if (process == null || mask == 0)
        {
            return;
        }
        try
        {
            if (process.HasExited)
            {
                return;
            }
            process.ProcessorAffinity = new IntPtr(mask);
            if (trace != null)
            {
                trace.Mark(traceLabel, mask);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Scheduling);
        }
    }

    public void Update(int thermalLevel)
    {
        if (disposed || gameProc == null)
        {
            return;
        }

        try
        {
            if (gameProc.HasExited)
            {
                Dispose();
                return;
            }

            IntPtr mainWnd = CurrentGameWindow();
            bool iconic = mainWnd != IntPtr.Zero && NativeMethods.IsIconic(mainWnd);
            // While window handle isn't created yet (initial loading), treat as foreground for fast startup
            // & stable pacing.
            bool isFg = (mainWnd == IntPtr.Zero) || (NativeMethods.IsProcessForeground(gameProc.Id) && !iconic);
            int want = isFg ? 1 : 0;
            int line = (int)SystemInformation.PowerStatus.PowerLineStatus;
            bool currentBattery = PacingPower.OnBattery(battery, line);
            bool supplyChanged = currentBattery != battery;
            battery = currentBattery;
            if (want != lastState || (isFg && (thermalLevel != lastThermal || supplyChanged)))
            {
                ApplyState(isFg, thermalLevel);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Scheduling);
        }
    }

    private IntPtr CurrentGameWindow()
    {
        IntPtr window = gameProc.MainWindowHandle;
        if (window == IntPtr.Zero)
        {
            return window;
        }

        uint owner;
        NativeMethods.GetWindowThreadProcessId(window, out owner);
        if (owner == (uint)gameProc.Id)
        {
            return window;
        }

        // Process caches a nonzero HWND even after the game closes it during a scene transition.
        gameProc.Refresh();
        return gameProc.MainWindowHandle;
    }

    private void ApplyState(bool foreground, int thermalLevel)
    {
        if (gameProc == null)
        {
            return;
        }
        try
        {
            if (gameProc.HasExited)
            {
                Dispose();
                return;
            }

            lastState = foreground ? 1 : 0;
            lastThermal = thermalLevel;
            if (foreground)
            {
                AcquireHighResTimer();
                ApplyForegroundPolicy(thermalLevel);
            }
            else
            {
                ReleaseHighResTimer();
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
        gameProc.PriorityClass = PacingPower.ForegroundPriority(battery, thermalLevel);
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
        bool ecoApplied = NativeMethods.TrySetPowerThrottling(gameProc.Handle, true);
        NativeMethods.TrySetMemoryPriority(gameProc.Handle,
                                           NativeMethods.MEMORY_PRIORITY_VERY_LOW);
        gameProc.PriorityClass = ProcessPriorityClass.BelowNormal;
        if (trace != null)
        {
            trace.Mark("bg_eco_qos_enabled", ecoApplied ? 1 : 0);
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
            AcquireNtTimer();
        }
    }

    private void AcquireNtTimer()
    {
        try
        {
            uint actual;
            if (NativeMethods.NtSetTimerResolution(5000, true, out actual) != 0)
            {
                return;
            }
            ntTimerActive = true;
            if (trace != null)
            {
                trace.Mark("timer_resolution_100ns", actual);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Clock);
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
        disposed = true;
        ReleaseHighResTimer();
    }
}
}
