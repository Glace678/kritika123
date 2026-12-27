// 【模块职责】内存、刷新率与帧目标选择。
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
internal static partial class P9Adapter
{
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct DisplayDevice
    {
        public int cb;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string Name;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string Description;
        public int State;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string Id;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string Key;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern bool EnumDisplayDevices(string device, uint index, ref DisplayDevice info,
                                                  uint flags);

    // Exact device classes only. If a vendor exposes a 32-bit AdapterRAM, 4 GiB+ is a tier, not a byte
    // count.
    [DllImport("kernel32.dll")]
    private static extern bool GetPhysicallyInstalledSystemMemory(out ulong kb);
    [DllImport("user32.dll")]
    private static extern uint MsgWaitForMultipleObjects(uint count, IntPtr[] handles, bool all, uint ms,
                                                         uint mask);

    internal static int MemoryMiB()
    {
        ulong kb;
        try
        {
            if (NativeMethods.IsVistaOrLater() && GetPhysicallyInstalledSystemMemory(out kb))
            {
                return (int)Math.Min(1048576UL, kb / 1024);
            }
        }
        catch (EntryPointNotFoundException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        try
        {
            NativeMethods.MEMORYSTATUSEX st = new NativeMethods.MEMORYSTATUSEX();
            st.dwLength = (uint)Marshal.SizeOf(typeof(NativeMethods.MEMORYSTATUSEX));
            if (NativeMethods.GlobalMemoryStatusEx(ref st) && st.ullTotalPhys > 0)
            {
                return (int)Math.Min(1048576UL, st.ullTotalPhys / (1024UL * 1024UL));
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        return 4096;
    }
    internal static bool WaitForExit(Process process)
    {
        // Messages (tray and DPI changes) still wake this thread immediately; 400ms allows rapid FG/BG
        // governor response at ~0% CPU.
        uint wait = MsgWaitForMultipleObjects(1, new[] { process.Handle }, false, 400, 0x04ff);
        if (wait == 0)
        {
            return true;
        }

        return wait == UInt32.MaxValue ? process.WaitForExit(400) : process.HasExited;
    }
    internal static int NormalizeRefreshHz(int rawHz)
    {
        // Windows EnumDisplaySettings truncates fractional modes (59.94->59, 119.88->119, 143.98->143,
        // 164.96->164, 239.96->239).
        switch (rawHz)
        {
        case 59:
            return 60;
        case 74:
            return 75;
        case 89:
            return 90;
        case 99:
            return 100;
        case 119:
            return 120;
        case 143:
            return 144;
        case 164:
            return 165;
        case 179:
            return 180;
        case 239:
            return 240;
        case 299:
            return 300;
        case 359:
            return 360;
        default:
            return rawHz;
        }
    }
    internal static int ActiveDisplayHz()
    {
        try
        {
            NativeMethods.DEVMODE current = new NativeMethods.DEVMODE();
            current.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            if (!NativeMethods.EnumDisplaySettings(null, -1, ref current))
            {
                return 0;
            }
            if (current.dmDisplayFrequency >= 30 && current.dmDisplayFrequency <= 360)
            {
                return NormalizeRefreshHz(current.dmDisplayFrequency);
            }
            return HighestDisplayHz(current.dmPelsWidth, current.dmPelsHeight);
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        return 0;
    }
    private static int HighestDisplayHz(int width, int height)
    {
        int highest = 0;
        var mode = new NativeMethods.DEVMODE();
        mode.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
        for (int index = 0; NativeMethods.EnumDisplaySettings(null, index, ref mode); index++)
        {
            int hz = mode.dmDisplayFrequency;
            if (mode.dmBitsPerPel == 32 && mode.dmPelsWidth == width && mode.dmPelsHeight == height &&
                hz >= 30 && hz <= 360 && hz > highest)
            {
                highest = hz;
            }
        }
        return highest == 0 ? 0 : NormalizeRefreshHz(highest);
    }

    internal static int HarmonicDivisor(int displayHz, int maxCap)
    {
        if (displayHz <= 0)
        {
            return Math.Max(30, maxCap);
        }

        if (displayHz <= maxCap)
        {
            return displayHz;
        }

        for (int div = 2; div <= 6; div++)
        {
            if (displayHz % div == 0)
            {
                int candidate = displayHz / div;
                if (candidate <= maxCap && candidate >= 30)
                {
                    return candidate;
                }
            }
        }
        return Math.Max(30, Math.Min(displayHz, maxCap));
    }
    internal static bool IsPotatoProfile(string profile)
    {
        return profile == "potato-512mb-720p-30fps";
    }

    internal static bool IsCoolProfile(string profile)
    {
        return profile != null && profile.IndexOf("-cool-", StringComparison.Ordinal) >= 0;
    }

    internal static bool IsHandheldEcoProfile(string profile)
    {
        return profile == "handheld-60hz-eco";
    }

    internal static bool PreferPowerSaving(string profile, bool onBattery)
    {
        return onBattery || IsCoolProfile(profile) || IsPotatoProfile(profile) ||
               IsHandheldEcoProfile(profile);
    }

    internal static void ResolveFrameTarget(string profile, int displayHz, bool battery, string explicitFps,
                                            bool matchMonitorHz, out int? targetFps, out int? physxHz)
    {
        targetFps = null;
        physxHz = null;
        if (profile == LaunchOptions.Baseline)
        {
            return;
        }

        int resolved = 0;
        if (!string.IsNullOrEmpty(explicitFps))
        {
            int parsed;
            if (int.TryParse(explicitFps, NumberStyles.None, CultureInfo.InvariantCulture, out parsed) &&
                parsed >= 30 && parsed <= 360)
            {
                resolved = parsed;
            }
        }
        else if (matchMonitorHz && displayHz >= 30 && profile != LaunchOptions.Existing)
        {
            if (IsPotatoProfile(profile))
            {
                resolved = HarmonicDivisor(displayHz, 45);
            }
            else if (battery || IsCoolProfile(profile) || IsHandheldEcoProfile(profile))
            {
                resolved = HarmonicDivisor(displayHz, 60);
            }
            else
            // Match active display's exact native refresh rate (60/75/90/120/144/165/180/240Hz): zero
            // wasted frames above Hz, full smoothness.
            {
                resolved = displayHz;
            }
        }
        if (resolved >= 30)
        {
            targetFps = resolved;
            // Keep PhysX step strictly harmonic (1:1 up to 240Hz, 2:1 above 240Hz) to eliminate
            // physics-vs-render frame-beat judder.
            physxHz = resolved <= 240 ? resolved : Math.Max(120, resolved / 2);
        }
    }
}
}
