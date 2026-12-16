// 【模块职责】提供 Windows 本机启动、档位选择、启动追踪与缓存预热。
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

[assembly:AssemblyTitle("疾风之刃 单机版")]
[assembly:AssemblyDescription("《疾风之刃》本地单机版一键启动程序")]
[assembly:AssemblyProduct("疾风之刃")]
[assembly:AssemblyVersion("4.0.0.0")]
[assembly:AssemblyFileVersion("4.0.0.0")]

namespace KritikaOfflineLauncher
{
internal static class NativeMethods
{
    public const int SW_RESTORE = 9;

    [DllImport("user32.dll")]
    public static extern bool SetProcessDPIAware();

    [DllImport("user32.dll")]
    public static extern bool ShowWindow(IntPtr hWnd, int nCmdShow);

    [DllImport("user32.dll")]
    public static extern bool SetForegroundWindow(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsIconic(IntPtr hWnd);

    [DllImport("user32.dll")]
    public static extern bool IsWindowVisible(IntPtr hWnd);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DEVMODE
    {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string dmDeviceName;
        public short dmSpecVersion;
        public short dmDriverVersion;
        public short dmSize;
        public short dmDriverExtra;
        public int dmFields;
        public int dmPositionX;
        public int dmPositionY;
        public int dmDisplayOrientation;
        public int dmDisplayFixedOutput;
        public short dmColor;
        public short dmDuplex;
        public short dmYResolution;
        public short dmTTOption;
        public short dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)]
        public string dmFormName;
        public short dmLogPixels;
        public int dmBitsPerPel;
        public int dmPelsWidth;
        public int dmPelsHeight;
        public int dmDisplayFlags;
        public int dmDisplayFrequency;
        public int dmICMMethod;
        public int dmICMIntent;
        public int dmMediaType;
        public int dmDitherType;
        public int dmReserved1;
        public int dmReserved2;
        public int dmPanningWidth;
        public int dmPanningHeight;
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern bool EnumDisplaySettings(string lpszDeviceName, int iModeNum, ref DEVMODE lpDevMode);

    [DllImport("user32.dll")]
    public static extern IntPtr GetForegroundWindow();

    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);

    [DllImport("winmm.dll")]
    public static extern uint timeBeginPeriod(uint uPeriod);

    [DllImport("winmm.dll")]
    public static extern uint timeEndPeriod(uint uPeriod);

    [DllImport("ntdll.dll")]
    public static extern int NtSetTimerResolution(uint DesiredResolution, bool SetResolution,
                                                  out uint CurrentResolution);

    public const int ProcessMemoryPriority = 0;
    public const int ProcessPowerThrottling = 4;
    public const uint MEMORY_PRIORITY_VERY_LOW = 1;
    public const uint MEMORY_PRIORITY_NORMAL = 5;
    public const uint PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1;
    public const uint PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1;
    public const uint PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4;

    [StructLayout(LayoutKind.Sequential)]
    public struct MEMORY_PRIORITY_INFORMATION
    {
        public uint MemoryPriority;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct PROCESS_POWER_THROTTLING_STATE
    {
        public uint Version;
        public uint ControlMask;
        public uint StateMask;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool SetProcessInformation(IntPtr hProcess, int ProcessInformationClass,
                                                    ref PROCESS_POWER_THROTTLING_STATE ProcessInformation,
                                                    uint ProcessInformationSize);

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool SetProcessInformation(IntPtr hProcess, int ProcessInformationClass,
                                                    ref MEMORY_PRIORITY_INFORMATION ProcessInformation,
                                                    uint ProcessInformationSize);

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct RTL_OSVERSIONINFOW
    {
        public uint dwOSVersionInfoSize;
        public uint dwMajorVersion;
        public uint dwMinorVersion;
        public uint dwBuildNumber;
        public uint dwPlatformId;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)]
        public string szCSDVersion;
    }

    [DllImport("ntdll.dll")]
    private static extern int RtlGetVersion(ref RTL_OSVERSIONINFOW lpVersionInformation);

    [StructLayout(LayoutKind.Sequential)]
    public struct MEMORYSTATUSEX
    {
        public uint dwLength;
        public uint dwMemoryLoad;
        public ulong ullTotalPhys;
        public ulong ullAvailPhys;
        public ulong ullTotalPageFile;
        public ulong ullAvailPageFile;
        public ulong ullTotalVirtual;
        public ulong ullAvailVirtual;
        public ulong ullAvailExtendedVirtual;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    public static extern bool GlobalMemoryStatusEx(ref MEMORYSTATUSEX lpBuffer);

    private static bool osVersionCached;
    private static int osMajor, osMinor, osBuild;

    public static void GetTrueWindowsVersion(out int major, out int minor, out int build)
    {
        if (!osVersionCached)
        {
            try
            {
                RTL_OSVERSIONINFOW info = new RTL_OSVERSIONINFOW();
                info.dwOSVersionInfoSize = (uint)Marshal.SizeOf(typeof(RTL_OSVERSIONINFOW));
                if (RtlGetVersion(ref info) == 0 && info.dwMajorVersion > 0)
                {
                    osMajor = (int)info.dwMajorVersion;
                    osMinor = (int)info.dwMinorVersion;
                    osBuild = (int)info.dwBuildNumber;
                    osVersionCached = true;
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Environment);
            }
            if (!osVersionCached)
            {
                Version fallbackVersion = Environment.OSVersion.Version;
                osMajor = fallbackVersion.Major;
                osMinor = fallbackVersion.Minor;
                osBuild = fallbackVersion.Build;
                osVersionCached = true;
            }
        }
        major = osMajor;
        minor = osMinor;
        build = osBuild;
    }

    public static string OsFriendlyName()
    {
        int maj, min, bld;
        GetTrueWindowsVersion(out maj, out min, out bld);
        if (maj == 5 && min == 1)
        {
            return "Windows XP (NT 5.1)";
        }

        if (maj == 5 && min == 2)
        {
            return "Windows XP x64 / Server 2003 (NT 5.2)";
        }

        if (maj == 6 && min == 0)
        {
            return "Windows Vista (NT 6.0)";
        }

        if (maj == 6 && min == 1)
        {
            return "Windows 7 (NT 6.1)";
        }

        if (maj == 6 && min == 2)
        {
            return "Windows 8 (NT 6.2)";
        }

        if (maj == 6 && min == 3)
        {
            return "Windows 8.1 (NT 6.3)";
        }

        if (maj == 10 && bld >= 22000)
        {
            return "Windows 11 (NT 10.0." + bld + ")";
        }

        if (maj >= 10)
        {
            return "Windows 10 (NT " + maj + "." + min + "." + bld + ")";
        }

        return "Windows NT " + maj + "." + min + "." + bld;
    }

    public static bool IsVistaOrLater()
    {
        int maj, min, bld;
        GetTrueWindowsVersion(out maj, out min, out bld);
        return maj >= 6;
    }

    public static bool IsWin8OrLater()
    {
        int maj, min, bld;
        GetTrueWindowsVersion(out maj, out min, out bld);
        return maj > 6 || (maj == 6 && min >= 2);
    }

    public static bool SupportsZgcOnWindows()
    {
        // ZGC on Windows requires VirtualAlloc2/MapViewOfFile3 (Windows 10 1803 / Build 17134+).
        int maj, min, bld;
        GetTrueWindowsVersion(out maj, out min, out bld);
        return maj > 10 || (maj == 10 && bld >= 17134);
    }

    public static bool SupportsWin10FlipUpgrade()
    {
        int maj, min, bld;
        GetTrueWindowsVersion(out maj, out min, out bld);
        return maj > 10 || (maj == 10 && bld >= 19041);
    }

    public static bool SupportsLocalBundledJava()
    {
        // Bundled OpenJDK 25 x64 is Subsystem 6.0 (Vista/Win7 SP1 x64+). XP and 32-bit Windows use
        // remote-server mode.
        return IsVistaOrLater() && Environment.Is64BitOperatingSystem;
    }

    public static Font PickUiFont(float size, FontStyle style)
    {
        string[] candidates = { "Microsoft YaHei UI", "Microsoft YaHei", "SimSun", "Tahoma" };
        try
        {
            using (var installed = new System.Drawing.Text.InstalledFontCollection())
            {
                Font matchingFont = FindInstalledFont(installed, candidates, size, style);
                if (matchingFont != null)
                {
                    return matchingFont;
                }
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Display);
        }
        return new Font(SystemFonts.MessageBoxFont.FontFamily, size, style);
    }

    private static Font FindInstalledFont(System.Drawing.Text.InstalledFontCollection installed,
        string[] candidates, float size, FontStyle style)
    {
        foreach (string want in candidates)
        {
            foreach (FontFamily fam in installed.Families)
            {
                if (string.Equals(fam.Name, want, StringComparison.OrdinalIgnoreCase))
                {
                    return new Font(want, size, style);
                }
            }
        }
        return null;
    }

    public static void SafeReplaceFile(string tempPath, string targetPath)
    {
        if (!File.Exists(targetPath))
        {
            File.Move(tempPath, targetPath);
            return;
        }
        try
        {
            File.Replace(tempPath, targetPath, null);
            return;
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Replace);
        }
        catch (PlatformNotSupportedException)
        {
            FallbackJournal.Observe(FallbackKind.Replace);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Replace);
        }
        // Windows XP / FAT32 fallback: atomic-like swap via temporary backup.
        string bak = targetPath + ".bak-" + Guid.NewGuid().ToString("N");
        File.Move(targetPath, bak);
        try
        {
            File.Move(tempPath, targetPath);
            try
            {
                File.Delete(bak);
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Recovery);
            }
        }
        catch
        {
            try
            {
                if (!File.Exists(targetPath) && File.Exists(bak))
                {
                    File.Move(bak, targetPath);
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Recovery);
            }
            throw;
        }
    }

    public static bool TrySetMemoryPriority(IntPtr processHandle, uint priority)
    {
        if (processHandle == IntPtr.Zero || !IsWin8OrLater())
        {
            return false;
        }

        try
        {
            MEMORY_PRIORITY_INFORMATION info = new MEMORY_PRIORITY_INFORMATION();
            info.MemoryPriority = priority;
            return SetProcessInformation(processHandle, ProcessMemoryPriority, ref info,
                                         (uint)Marshal.SizeOf(typeof(MEMORY_PRIORITY_INFORMATION)));
        }
        catch (EntryPointNotFoundException)
        {
            return false;
        }
        catch (DllNotFoundException)
        {
            return false;
        }
    }

    public static bool EnsureWin11FlipPreference(string exePath, bool preferPowerSavingGpu)
    {
        if (!SupportsWin10FlipUpgrade())
        {
            return false;
        }

        try
        {
            string full = Path.GetFullPath(exePath);
            using (var key = Microsoft.Win32.Registry.CurrentUser.CreateSubKey(
                       @"Software\Microsoft\DirectX\UserGpuPreferences"))
            {
                if (key == null)
                {
                    return false;
                }

                string current = key.GetValue(full) as string;
                string next = current == null ? "" : current.Trim();
                bool hasSwap =
                    next.IndexOf("SwapEffectUpgradeEnable=", StringComparison.OrdinalIgnoreCase) >= 0;
                bool hasGpu = next.IndexOf("GpuPreference=", StringComparison.OrdinalIgnoreCase) >= 0;
                if (next.Length > 0 && !next.EndsWith(";", StringComparison.Ordinal))
                {
                    next += ";";
                }

                if (!hasGpu)
                {
                    next += preferPowerSavingGpu ? "GpuPreference=1;" : "GpuPreference=2;";
                }

                if (!hasSwap)
                {
                    next += "SwapEffectUpgradeEnable=1;";
                }

                if (!string.Equals(next, current, StringComparison.Ordinal))
                {
                    key.SetValue(full, next, Microsoft.Win32.RegistryValueKind.String);
                }

                return true;
            }
        }
        catch
        {
            return false;
        }
    }

    public static string ReadWin11FlipPreference(string exePath)
    {
        if (!SupportsWin10FlipUpgrade())
        {
            return "not_applicable_legacy_os";
        }

        try
        {
            string full = Path.GetFullPath(exePath);
            using (var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(
                       @"Software\Microsoft\DirectX\UserGpuPreferences"))
            {
                if (key == null)
                {
                    return "unset";
                }

                string val = key.GetValue(full) as string;
                return string.IsNullOrEmpty(val) ? "unset" : val;
            }
        }
        catch
        {
            return "unavailable";
        }
    }

    public static bool TrySetPowerThrottling(IntPtr processHandle, bool enableEcoQos)
    {
        if (processHandle == IntPtr.Zero || !IsWin8OrLater())
        {
            return false;
        }

        uint size = (uint)Marshal.SizeOf(typeof(PROCESS_POWER_THROTTLING_STATE));
        try
        {
            PROCESS_POWER_THROTTLING_STATE state = new PROCESS_POWER_THROTTLING_STATE();
            state.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
            state.ControlMask =
                PROCESS_POWER_THROTTLING_EXECUTION_SPEED | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION;
            state.StateMask = enableEcoQos ? (PROCESS_POWER_THROTTLING_EXECUTION_SPEED |
                                              PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION)
                                           : 0U;
            if (SetProcessInformation(processHandle, ProcessPowerThrottling, ref state, size))
            {
                return true;
            }

            // Windows 10 pre-21H2 only supports EXECUTION_SPEED without IGNORE_TIMER_RESOLUTION.
            state.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED;
            state.StateMask = enableEcoQos ? PROCESS_POWER_THROTTLING_EXECUTION_SPEED : 0U;
            return SetProcessInformation(processHandle, ProcessPowerThrottling, ref state, size);
        }
        catch (EntryPointNotFoundException)
        {
            return false;
        }
        catch (DllNotFoundException)
        {
            return false;
        }
    }
}

internal sealed class SplashForm : Form
{
    private readonly Label statusLabel;

    public SplashForm(string splashImagePath, string iconPath)
    {
        this.FormBorderStyle = FormBorderStyle.None;
        this.StartPosition = FormStartPosition.CenterScreen;
        this.ShowInTaskbar = true;
        this.TopMost = true;
        this.Text = "疾风之刃";
        this.ClientSize = new Size(560, 356);
        this.BackColor = Color.FromArgb(18, 20, 26);

        if (File.Exists(iconPath))
        {
            try
            {
                this.Icon = new Icon(iconPath);
            }
            catch
            {
                LocalFallbackDiagnostics.iconLoad();
            }
        }

        PictureBox pic = new PictureBox();
        pic.Dock = DockStyle.Top;
        pic.Height = 304;
        pic.SizeMode = PictureBoxSizeMode.Zoom;
        pic.BackColor = Color.FromArgb(14, 16, 22);
        if (File.Exists(splashImagePath))
        {
            try
            {
                using (FileStream fs =
                           new FileStream(splashImagePath, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
                {
                    pic.Image = Image.FromStream(fs);
                }
            }
            catch
            {
                LocalFallbackDiagnostics.imageLoad();
            }
        }

        Panel footer = new Panel();
        footer.Dock = DockStyle.Fill;
        footer.BackColor = Color.FromArgb(24, 27, 36);
        footer.Padding = new Padding(14, 0, 14, 0);

        statusLabel = new Label();
        statusLabel.Dock = DockStyle.Fill;
        statusLabel.ForeColor = Color.FromArgb(235, 240, 248);
        statusLabel.Font = NativeMethods.PickUiFont(9.5f, FontStyle.Regular);
        statusLabel.TextAlign = ContentAlignment.MiddleLeft;
        statusLabel.Text = "正在启动《疾风之刃》本地服务端，请稍候...";

        ProgressBar bar = new ProgressBar();
        bar.Dock = DockStyle.Bottom;
        bar.Height = 4;
        bar.Style = ProgressBarStyle.Marquee;
        bar.MarqueeAnimationSpeed = 28;

        footer.Controls.Add(statusLabel);
        this.Controls.Add(footer);
        this.Controls.Add(pic);
        this.Controls.Add(bar);
    }

    public void SetStatus(string text)
    {
        if (this.IsDisposed)
        {
            return;
        }

        if (this.InvokeRequired)
        {
            try
            {
                this.BeginInvoke((Action)(delegate
                {
                    SetStatus(text);
                }));
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Display);
            }
            return;
        }
        statusLabel.Text = text;
    }
}

internal static class P9Adapter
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
            if (NativeMethods.EnumDisplaySettings(null, -1, ref current))
            {
                if (current.dmDisplayFrequency >= 30 && current.dmDisplayFrequency <= 360)
                {
                    return NormalizeRefreshHz(current.dmDisplayFrequency);
                }

                int curW = current.dmPelsWidth;
                int curH = current.dmPelsHeight;
                int best = 0;
                NativeMethods.DEVMODE probe = new NativeMethods.DEVMODE();
                probe.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
                for (int modeIndex = 0; NativeMethods.EnumDisplaySettings(null, modeIndex, ref probe);
                     modeIndex++)
                {
                    if (probe.dmBitsPerPel == 32 && probe.dmPelsWidth == curW && probe.dmPelsHeight == curH &&
                        probe.dmDisplayFrequency >= 30 && probe.dmDisplayFrequency <= 360 &&
                        probe.dmDisplayFrequency > best)
                    {
                        best = probe.dmDisplayFrequency;
                    }
                }
                if (best >= 30)
                {
                    return NormalizeRefreshHz(best);
                }
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        return 0;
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
            if (profile == "potato-512mb-720p-30fps")
            {
                resolved = HarmonicDivisor(displayHz, 45);
            }

            else if (battery || profile.IndexOf("-cool-", StringComparison.Ordinal) >= 0 ||
                     profile == "handheld-60hz-eco")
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
    internal static void QueryCpuTopology(out int physicalCores, out int logicalProcessors)
    {
        logicalProcessors = Math.Max(1, Environment.ProcessorCount);
        physicalCores = logicalProcessors;
        try
        {
            int cores = ReadPhysicalProcessorCount();
            if (cores >= 1 && cores <= logicalProcessors)
            {
                physicalCores = cores;
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
    }
    private static int ReadPhysicalProcessorCount()
    {
        int cores = 0;
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   "SELECT NumberOfCores FROM Win32_Processor"))
        {
            using (var res = searcher.Get())
            {
                foreach (System.Management.ManagementObject item in res)
                {
                    using (item)
                    {
                        cores += Convert.ToInt32(item["NumberOfCores"], CultureInfo.InvariantCulture);
                    }
                }
            }
        }

        return cores;
    }

    internal static void ComputeAffinityMasks(int physicalCores, int logicalProcessors, out int gameMask,
                                              out int serverMask)
    {
        gameMask = 0;
        serverMask = 0;
        // x86 IntPtr is 32-bit signed: restrict bit indices strictly to [0..30].
        int lp = Math.Min(logicalProcessors, 30);
        if (lp < 6)
        {
            return;
        }

        bool hasSmt = logicalProcessors > physicalCores;
        bool isHybrid = hasSmt && logicalProcessors < physicalCores * 2;
        if (isHybrid)
        {
            // Intel hybrid topology: P-cores occupy logical CPUs [0 .. 2*pCores-1] with SMT pairs (2i,
            // 2i+1); E-cores follow.
            int pCores = Math.Max(1, logicalProcessors - physicalCores);
            if (pCores <= 2)
            {
                // 2P+8E ultrabooks (e.g. i5-1235U/1335U): keep JFZR on all 4 P-core threads, zero E-core
                // bounce.
                for (int bit = 0; bit < Math.Min(pCores * 2, lp); bit++)
                {
                    gameMask |= (1 << bit);
                }
            }
            else
            {
                int use = Math.Min(6, pCores);
                for (int logicalIndex = 0; logicalIndex < use && (logicalIndex * 2) < lp; logicalIndex++)
                {
                    gameMask |= (1 << (logicalIndex * 2));
                }
            }
        }
        else if (hasSmt)
        {
            // Symmetric SMT (e.g. 4C/8T, 6C/12T, 8C/16T): pick 4-6 distinct even physical cores, leaving
            // tail cores for OS + local server.
            int use = physicalCores >= 8 ? 6 : 4;
            for (int logicalIndex = 0; logicalIndex < use && (logicalIndex * 2) < lp; logicalIndex++)
            {
                gameMask |= (1 << (logicalIndex * 2));
            }
        }
        else if (lp >= 8)
        {
            int use = Math.Min(6, lp - 2);
            for (int logicalIndex = 0; logicalIndex < use; logicalIndex++)
            {
                gameMask |= (1 << logicalIndex);
            }
        }
        if (lp >= 8)
        {
            // Pin local Java server to the last 2 logical CPUs (E-cores on hybrid, tail CCD cores on
            // symmetric) so it never preempts DX9 render thread.
            int candidate = (1 << (lp - 1)) | (1 << (lp - 2));
            if ((candidate & gameMask) == 0)
            {
                serverMask = candidate;
            }
        }
    }
    internal static int Warmup(int requested)
    {
        int memory = MemoryMiB();
        int allowed;
        if (memory < 6144)
        {
            allowed = 64;
        }
        else
        {
            if (memory < 10000)
            {
                allowed = 256;
            }
            else
            {
                if (memory < 16000)
                {
                    allowed = 512;
                }
                else
                {
                    allowed = 1024;
                }
            }
        };
        return Math.Min(requested, allowed);
    }
    private static int Score(string label, long vramMiB, bool battery, int ram)
    {
        string normalizedLabel = label.ToLowerInvariant().Replace("(r)", "").Replace("(tm)", "");
        bool arcCard = Regex.IsMatch(normalizedLabel, @"arc\s+[ab]\d{3}");
        bool integrated = !arcCard && (normalizedLabel.Contains("intel") ||
                                       Regex.IsMatch(normalizedLabel, @"vega\s+(\d+)|radeon\s+\d{3}m\b") ||
                                       normalizedLabel.Contains("radeon graphics"));
        if (ram <= 4096 || (!integrated && vramMiB > 0 && vramMiB < 900) ||
            Regex.IsMatch(normalizedLabel,
                          @"gt (630|640|710|730|740)\b|radeon (hd (6670|6770|6850)|r[57] 240)\b|hd " +
                              @"graphics (4000|4400|4600|500|510|5500)\b|uhd graphics 600\b"))
        {
            return 0;
        }

        if (integrated || battery)
        {
            return !battery && Regex.IsMatch(normalizedLabel, @"iris xe|arc |radeon (680m|760m|780m|880m|890m)")
                       ? 3
                       : 2;
        }

        if (vramMiB > 0 && vramMiB < 1800 ||
            Regex.IsMatch(
                normalizedLabel,
                @"gtx (650|660|670|680|750(?! ti)|850m|860m)\b|gt (650m|1030)\b|hd 7\d{3}|260x|mx150"))
        {
            return 1;
        }

        if (vramMiB > 0 && vramMiB < 3000 ||
            Regex.IsMatch(normalizedLabel, @"gtx (750 ti|760|9\d\d|1050)|mx\d+|rx (4\d\d|5[567]0)\b|arc a3"))
        {
            return 4;
        }

        if (Regex.IsMatch(normalizedLabel, @"rtx (40[789]0|50[789]0|5060 ti)|rx (7900|9070)"))
        {
            return 7;
        }

        if (Regex.IsMatch(normalizedLabel, @"rtx (30[6789]0|40\d\d|50\d\d)|rx (6[789]|7[78])|arc (a7|b5)"))
        {
            return 6;
        }

        if (normalizedLabel.Contains("nvidia") || normalizedLabel.Contains("geforce") ||
            normalizedLabel.Contains("radeon") || arcCard)
        {
            return 5;
        }

        return -1;
    }
    internal static string SelectTier(string model, long vramMiB, bool battery, int memory)
    {
        int tier = Score(model, vramMiB, battery, memory);
        return tier < 0 ? LaunchOptions.Existing : LaunchOptions.Names[11 + tier];
    }
    public static string Choose(bool battery, IEnumerable<string> adapters)
    {
        int band = -1, ram = MemoryMiB();
        foreach (string name in adapters)
        {
            band = Math.Max(band, Score(name, 0, battery, ram));
        }

        return band < 0 ? LaunchOptions.Existing : LaunchOptions.Names[11 + band];
    }
    private static long Dedicated(string label, uint raw)
    {
        // HardwareInformation.qwMemorySize, where supplied, handles adapters with > 4 GiB correctly.
        try
        {
            using (var root = Microsoft.Win32.Registry.LocalMachine.OpenSubKey(
                       @"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"))
            {
                long? dedicated = ReadDedicatedRegistryMiB(root, label);
                if (dedicated.HasValue)
                {
                    return dedicated.Value;
                }
            }
        }
        catch (System.Security.SecurityException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Environment);
        }
        return raw >= 0xfff00000U ? 4096 : raw / 1048576L;
    }
    private static long? ReadDedicatedRegistryMiB(Microsoft.Win32.RegistryKey root, string label)
    {
        if (root == null)
        {
            return null;
        }
        foreach (string slot in root.GetSubKeyNames())
        {
            if (!Regex.IsMatch(slot, @"^\d{4}$"))
            {
                continue;
            }
            using (var entry = root.OpenSubKey(slot))
            {
                long? dedicated = ReadMatchingDedicatedSlot(entry, label);
                if (dedicated.HasValue)
                {
                    return dedicated;
                }
            }
        }
        return null;
    }

    private static long? ReadMatchingDedicatedSlot(Microsoft.Win32.RegistryKey entry, string label)
    {
        if (entry == null || !String.Equals(label, entry.GetValue("DriverDesc") as string,
                                            StringComparison.OrdinalIgnoreCase))
        {
            return null;
        }
        object memoryValue = entry.GetValue("HardwareInformation.qwMemorySize");
        if (memoryValue is long && (long)memoryValue > 0)
        {
            return (long)memoryValue / 1048576;
        }
        return null;
    }

    public static string Probe()
    {
        bool battery = SystemInformation.PowerStatus.PowerLineStatus == PowerLineStatus.Offline;
        int best = -1;
        int ram = MemoryMiB();
        try
        {
            ScoreVideoControllers(battery, ram, ref best);
        }
        catch (Exception error)
        {
            if (error is OutOfMemoryException)
            {
                throw;
            }
        }
        if (best >= 0)
        {
            return LaunchOptions.Names[11 + best];
        }

        var adapters = new List<string>();
        for (uint adapterIndex = 0; adapterIndex < 32; adapterIndex++)
        {
            DisplayDevice item = new DisplayDevice();
            item.cb = Marshal.SizeOf(typeof(DisplayDevice));
            if (!EnumDisplayDevices(null, adapterIndex, ref item, 0))
            {
                break;
            }

            if (!String.IsNullOrEmpty(item.Description))
            {
                adapters.Add(item.Description);
            }
        }
        return Choose(battery, adapters);
    }
    private static void ScoreVideoControllers(bool battery, int ram, ref int best)
    {
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   "SELECT Name,AdapterRAM FROM Win32_VideoController"))
        {
            using (var result = searcher.Get())
            {
                foreach (System.Management.ManagementObject item in result)
                {
                    using (item)
                    {
                        string label = Convert.ToString(item["Name"], CultureInfo.InvariantCulture);
                        uint bytes =
                            Convert.ToUInt32(item["AdapterRAM"] ?? 0U, CultureInfo.InvariantCulture);
                        best = Math.Max(best, Score(label, Dedicated(label, bytes), battery, ram));
                    }
                }
            }
        }
    }

    public static bool Eco(string profile)
    {
        return profile.StartsWith("ultrabook-", StringComparison.Ordinal) ||
               profile.StartsWith("potato-", StringComparison.Ordinal) ||
               profile.StartsWith("legacy-", StringComparison.Ordinal) ||
               profile.StartsWith("handheld-", StringComparison.Ordinal);
    }
}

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

// ACPI reports a thermal zone, not necessarily the GPU. Missing sensors never become fake zero readings.
internal sealed class ThermalMonitor
{
    private volatile bool stopped;
    private int level;
    internal int Level
    {
        get {
            return Thread.VolatileRead(ref level);
        }
    }
    internal static int Step(int old, double celsius)
    {
        if (Double.IsNaN(celsius) || celsius < 0 || celsius > 125)
        {
            return old;
        }

        if (celsius >= 88)
        {
            return 2;
        }

        if (old == 2 && celsius >= 80)
        {
            return 2;
        }

        if (celsius >= 74)
        {
            return 1;
        }

        if (old >= 1 && celsius >= 66)
        {
            return 1;
        }

        return 0;
    }
    private void Poll()
    {
        while (!stopped)
        {
            try
            {
                double hottest = ReadHottestAcpiZone();
                if (Double.IsNaN(hottest))
                {
                    return;
                }

                Interlocked.Exchange(ref level, Step(Level, hottest));
            }
            catch (Exception)
            {
                return;
            }
            Thread.Sleep(7500);
        }
    }

    private static double ReadHottestAcpiZone()
    {
        double hottest = Double.NaN;
        using (var searcher = new System.Management.ManagementObjectSearcher(
                   @"root\WMI", "SELECT CurrentTemperature FROM MSAcpi_ThermalZoneTemperature"))
        {
            using (var values = searcher.Get())
            {
                foreach (System.Management.ManagementObject thermalZone in values)
                {
                    using (thermalZone)
                    {
                        hottest = MaxValidTemperature(hottest, thermalZone);
                    }
                }
            }
        }

        return hottest;
    }

    private static double MaxValidTemperature(double hottest, System.Management.ManagementObject thermalZone)
    {
        double celsius = Convert.ToDouble(thermalZone["CurrentTemperature"], CultureInfo.InvariantCulture)
            / 10.0 - 273.15;
        if (celsius >= 0 && celsius <= 125 && (Double.IsNaN(hottest) || celsius > hottest))
        {
            return celsius;
        }
        return hottest;
    }

    public void Start()
    {
        new Thread(Poll) { IsBackground = true, Priority = ThreadPriority.Lowest }.Start();
    }
    public void Stop()
    {
        stopped = true;
    }
    public static int FrameReport(string path, string destination)
    {
        // Read one frame duration in milliseconds per line, from an owner's display instrumentation.
        if (new FileInfo(path).Length > 33554432L || File.Exists(destination))
        {
            return 9;
        }

        var samples = new List<double>();
        foreach (string row in File.ReadLines(path))
        {
            double ms;
            if (!Double.TryParse(row, NumberStyles.Float, CultureInfo.InvariantCulture, out ms) ||
                !(ms >= 0.001 && ms < 60000) || samples.Count >= 1000000)
            {
                return 9;
            }

            samples.Add(ms);
        }
        if (samples.Count < 1000)
        {
            return 9;
        }

        samples.Sort();
        samples.Reverse();
        using (var stream = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
        {
            using (var writer = new StreamWriter(stream, new UTF8Encoding(false)))
            {
                writer.WriteLine("{" +
                                 String.Format(CultureInfo.InvariantCulture,
                                               "\"frames\":{0},\"low_1pct\":{1:F3},\"low_0_1pct\":{2:F3}",
                                               samples.Count, Slow(samples, .01), Slow(samples, .001)) +
                                 "}");
            }
        }

        return 0;
    }
    private static double Slow(List<double> times, double fraction)
    {
        int tailCount = (int)Math.Ceiling(fraction * times.Count);
        double sum = 0;
        for (int tailIndex = 0; tailIndex < tailCount; tailIndex++)
        {
            sum += times[tailIndex];
        }
        return 1000 * tailCount / sum;
    }
}

internal sealed class LaunchOptions
{
    public const string Baseline = "baseline";
    public const string Existing = "existing";
    public static readonly string[] Names = { "balanced-144hz",
                                              "ultra-144hz",
                                              "low-latency-physx",
                                              "flagship-144hz-rtx",
                                              "esports-240hz-lowlatency",
                                              "balanced-120hz-physx",
                                              "handheld-60hz-eco",
                                              "ultrabook-intel-cool-45fps",
                                              "ultrabook-intel-60fps",
                                              "desktop-gpu-balanced-144hz",
                                              "desktop-gpu-max-144hz",
                                              "potato-512mb-720p-30fps",
                                              "legacy-1gb-gtx650-hd7750-60fps",
                                              "ultrabook-igpu-cool-45fps",
                                              "ultrabook-igpu-60fps",
                                              "legacy-2gb-gtx750ti-rx550-60fps",
                                              "desktop-mid-120fps",
                                              "desktop-high-144hz",
                                              "desktop-ultra-240hz" };
    // Keep existing P4 and P6 profile ordering intact.
    public static IEnumerable<string> P6Profiles()
    {
        foreach (string name in Names)
        {
            if (IsP6Profile(name))
            {
                yield return name;
            }
        }
    }
    public bool SelfTest;
    public bool P6Health;
    public string P6Combo;
    public bool RepairOnly;
    public bool UseFastOverlay;
    public bool Diagnostic;
    public bool MatchMonitorHz = true;
    public bool NoEcoVram;
    public bool NoFlipOpt;
    public string Profile = Existing;
    public string RemoteServer;
    public string SelfTestOut;
    public string PerfDiagnoseOut;
    public string CompatReportOut;
    public string TracePath;
    public string DiagnosticFile = "Client.p4-session.log";
    public string Fps;
    public string RefreshLock;

    public static bool IsValidHost(string host)
    {
        if (string.IsNullOrEmpty(host) || host.Length > 128)
        {
            return false;
        }

        return Regex.IsMatch(host, @"^[A-Za-z0-9.-]+$", RegexOptions.CultureInvariant) &&
               !host.StartsWith("-", StringComparison.Ordinal) &&
               !host.StartsWith(".", StringComparison.Ordinal) &&
               !host.EndsWith(".", StringComparison.Ordinal) && !host.Contains("..");
    }

    public static bool IsLocalHost(string host)
    {
        return string.IsNullOrEmpty(host) ||
               string.Equals(host, "127.0.0.1", StringComparison.OrdinalIgnoreCase) ||
               string.Equals(host, "localhost", StringComparison.OrdinalIgnoreCase);
    }

    public static void SaveServerHost(string root, string host)
    {
        string target = Path.Combine(root, "launcher-server.txt");
        if (IsLocalHost(host))
        {
            if (File.Exists(target))
            {
                File.Delete(target);
            }

            return;
        }
        if (!IsValidHost(host))
        {
            throw new ArgumentException("服务器地址格式无效。");
        }

        string temp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temp, host.Trim() + "\r\n", new UTF8Encoding(false));
            NativeMethods.SafeReplaceFile(temp, target);
        }
        finally
        {
            if (File.Exists(temp))
            {
                File.Delete(temp);
            }
        }
    }

    public static LaunchOptions Parse(string[] args, string root)
    {
        LaunchOptions options = new LaunchOptions();
        ReadSavedPreferences(options, args.Length == 0, root);
        for (int argumentIndex = 0; argumentIndex < args.Length; argumentIndex++)
        {
            string option = args[argumentIndex].ToLowerInvariant();
            if (!ApplySwitch(options, option))
            {
                ApplyValueOption(options, option, args, ref argumentIndex);
            }
        }
        ValidateOptions(options, root);
        return options;
    }

    private static void ReadSavedPreferences(LaunchOptions options, bool noArguments, string root)
    {
        string pref = Path.Combine(root, "launcher-profile.txt");
        if (File.Exists(pref) && new FileInfo(pref).Length < 80)
        {
            string value = File.ReadAllText(pref).Trim();
            if (IsNamedProfile(value) || value == Existing || value == "auto")
            {
                options.Profile = value;
            }
        }
        else if (noArguments && Directory.Exists(Path.Combine(root, "profiles", "p9")))
        {
            options.Profile = "auto";
        }

        string srvPref = Path.Combine(root, "launcher-server.txt");
        if (File.Exists(srvPref) && new FileInfo(srvPref).Length < 256)
        {
            string host = File.ReadAllText(srvPref).Trim();
            if (!IsLocalHost(host) && IsValidHost(host))
            {
                options.RemoteServer = host;
            }
        }
    }

    private static bool ApplySwitch(LaunchOptions options, string option)
    {
        switch (option)
        {
        case "--p6-combo":
            options.P6Combo = "Apply";
            return true;
        case "--p6-rollback":
            options.P6Combo = "Rollback";
            return true;
        case "--p6-health":
            options.P6Health = true;
            return true;
        case "--self-test":
            options.SelfTest = true;
            return true;
        case "--repair-option":
            options.RepairOnly = true;
            return true;
        case "--fast-overlay":
            options.UseFastOverlay = true;
            return true;
        case "--no-match-hz":
            options.MatchMonitorHz = false;
            return true;
        case "--no-eco-vram":
            options.NoEcoVram = true;
            return true;
        case "--no-flip-opt":
            options.NoFlipOpt = true;
            return true;
        case "--diagnostic":
            options.Diagnostic = true;
            return true;
        default:
            return false;
        }
    }

    private static void ApplyValueOption(LaunchOptions options, string option, string[] args,
        ref int argumentIndex)
    {
        switch (option)
        {
        case "--server":
            string serverHost = Next(args, ref argumentIndex).Trim();
            options.RemoteServer = IsLocalHost(serverHost) ? null : serverHost;
            break;
        case "--perf-diagnose-out":
            options.PerfDiagnoseOut = Next(args, ref argumentIndex);
            break;
        case "--compat-report-out":
            options.CompatReportOut = Next(args, ref argumentIndex);
            break;
        case "--diagnostic-log":
            options.DiagnosticFile = Next(args, ref argumentIndex);
            options.Diagnostic = true;
            break;
        case "--profile":
            options.Profile = Next(args, ref argumentIndex).ToLowerInvariant();
            break;
        case "--self-test-out":
            options.SelfTestOut = Next(args, ref argumentIndex);
            break;
        case "--perf-trace":
            options.TracePath = Next(args, ref argumentIndex);
            break;
        case "--foreground-fps":
            options.Fps = Next(args, ref argumentIndex);
            break;
        case "--refresh-lock":
            options.RefreshLock = Next(args, ref argumentIndex);
            break;
        default:
            throw new ArgumentException("不支持的启动参数。");
        }
    }

    private static void ValidateOptions(LaunchOptions options, string root)
    {
        if (options.Profile == "auto")
        {
            string chosen = P9Adapter.Probe();
            options.Profile =
                File.Exists(Path.Combine(root, "profiles", "p9", chosen + ".xml")) ? chosen : Existing;
        }
        if (!Regex.IsMatch(options.DiagnosticFile, @"^Client\.p4-[a-z0-9-]{1,50}\.log$",
                           RegexOptions.CultureInvariant))
        {
            throw new ArgumentException("诊断文件名不符合本地命名规则。");
        }

        if (options.Profile != Existing && options.Profile != Baseline && !IsNamedProfile(options.Profile))
        {
            throw new ArgumentException("未知画质档位。");
        }

        if (options.RemoteServer != null && !IsValidHost(options.RemoteServer))
        {
            throw new ArgumentException("远程服务器地址格式无效（仅允许 IPv4 或域名）。");
        }

        if (options.Fps != null)
        {
            int parsedFps;
            if (!int.TryParse(options.Fps, NumberStyles.None, CultureInfo.InvariantCulture, out parsedFps) ||
                parsedFps < 30 || parsedFps > 360)
            {
                throw new ArgumentException("帧率仅允许 30 到 360 之间的整数。");
            }
        }
        if (options.RefreshLock != null && options.RefreshLock != "0" && options.RefreshLock != "1")
        {
            throw new ArgumentException("同步开关仅允许 0 或 1。");
        }

        if (options.Profile == Baseline &&
            (options.UseFastOverlay || options.Fps != null || options.RefreshLock != null))
        {
            throw new ArgumentException("基线不能同时启用优化覆盖层或帧率改写。");
        }

    }

    public static bool IsNamedProfile(string value)
    {
        return Array.IndexOf(Names, value) >= 0;
    }

    public static bool IsP6Profile(string name)
    {
        int profileIndex = Array.IndexOf(Names, name);
        return profileIndex >= 3 && profileIndex < 7;
    }

    public static bool IsP9Profile(string name)
    {
        return Array.IndexOf(Names, name) >= 7;
    }

    private static string Next(string[] args, ref int index)
    {
        if (index + 1 >= args.Length || args[index + 1].StartsWith("--", StringComparison.Ordinal))
        {
            throw new ArgumentException("启动参数缺少值。");
        }

        return args[++index];
    }

    public static void SaveChoice(string root, string profile)
    {
        if (profile != Existing && profile != "auto" && !IsNamedProfile(profile))
        {
            return;
        }

        string target = Path.Combine(root, "launcher-profile.txt");
        string temp = target + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temp, profile + "\r\n", new UTF8Encoding(false));
            NativeMethods.SafeReplaceFile(temp, target);
        }
        finally
        {
            if (File.Exists(temp))
            {
                File.Delete(temp);
            }
        }
    }
}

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

internal sealed class ProfileSettings
{
    private const int MiB = 1024 * 1024;
    private const string FastDirectory = "fast_overlay_p4";
    private static readonly HashSet<string> SupportedFastPaths =
        new HashSet<string>(StringComparer.Ordinal) { "PerformanceStateReferenceTable.xml",
                                                      "DefaultHigh.xml",
                                                      "DefaultMedium.xml",
                                                      "DefaultLow.xml",
                                                      "Database/FontConfig.txt",
                                                      "Database/FontConfig_zh-Hans.txt",
                                                      "Database/GlobalPreloading.xml",
                                                      "Database/MapRenderTimeInfo.xml" };

    public XmlElement System;
    public XmlElement Option;
    public int WarmupMiB = 64;

    public static ProfileSettings Read(string root, LaunchOptions options)
    {
        ProfileSettings result = new ProfileSettings();
        if (options.Profile == LaunchOptions.Baseline)
        {
            result.WarmupMiB = 0;
        }

        if (LaunchOptions.IsNamedProfile(options.Profile))
        {
            string file = Path.Combine(root, "profiles", options.Profile + ".xml");
            if (LaunchOptions.IsP9Profile(options.Profile))
            {
                file = Path.Combine(root, "profiles", "p9", options.Profile + ".xml");
            }

            if (LaunchOptions.IsP6Profile(options.Profile))
            {
                file = Path.Combine(root, "profiles", "p6", options.Profile + ".xml");
            }

            XmlElement spec = ReadXml(file, 65536).DocumentElement;
            if (spec == null || spec.Name != "KritikaProfile" || spec.GetAttribute("name") != options.Profile)
            {
                throw new FormatException("配置档与名称不匹配。");
            }

            result.System = RequiredChild(spec, "System");
            result.Option = RequiredChild(spec, "Option");
            if (!int.TryParse(spec.GetAttribute("warmupMiB"), out result.WarmupMiB) || result.WarmupMiB < 0 ||
                result.WarmupMiB > 1024)
            {
                throw new FormatException("配置档预热预算超界。");
            }

            ValidateSystem(result.System);
            ValidateOption(result.Option);
        }
        if (options.UseFastOverlay)
        {
            VerifyFastOverlay(root);
        }

        return result;
    }

    private static XmlElement RequiredChild(XmlElement element, string name)
    {
        XmlNodeList nodes = element.SelectNodes(name);
        if (nodes.Count != 1)
        {
            throw new FormatException("预设节点缺失或有重复：" + name);
        }

        return (XmlElement)nodes[0];
    }

    public static XmlDocument ReadXml(string path, long limit)
    {
        if (new FileInfo(path).Length > limit)
        {
            throw new FormatException("XML 大小超限。");
        }

        XmlReaderSettings settings = new XmlReaderSettings();
        settings.DtdProcessing = DtdProcessing.Prohibit;
        settings.XmlResolver = null;
        settings.MaxCharactersInDocument = limit;
        XmlDocument doc = new XmlDocument();
        doc.PreserveWhitespace = true;
        doc.XmlResolver = null;
        using (XmlReader reader = XmlReader.Create(path, settings))
        {
            doc.Load(reader);
        }

        return doc;
    }

    private static bool OneOf(string input, params string[] values)
    {
        return Array.IndexOf(values, input) >= 0;
    }

    private static void ValidateSystem(XmlElement system)
    {
        long caches = 0;
        HashSet<string> used = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (XmlElement section in Elements(system))
        {
            foreach (XmlElement prop in Elements(section))
            {
                string propertyKey = section.Name + "/" + prop.Name;
                string value = prop.GetAttribute("value");
                if (!used.Add(propertyKey) || prop.HasChildNodes || prop.Attributes.Count != 1)
                {
                    throw new FormatException("配置档包含重复或非叶子值。");
                }

                int cacheSize;
                if (TryValidateCache(propertyKey, value, out cacheSize))
                {
                    caches += cacheSize;
                }
                else
                {
                    ValidateScalarSetting(propertyKey, value);
                }
            }
        }

        if (caches > 512 * MiB)
        {
            throw new FormatException("缓存总预算超过 512 MiB。");
        }
    }

    private static bool TryValidateCache(string propertyKey, string value, out int cacheSize)
    {
        switch (propertyKey)
        {
        case "Cache/AnimationFormatCacheMemory":
        case "Cache/SkeletonFormatCacheMemory":
        case "Cache/BlendingFormatCacheMemory":
        case "Cache/MeshFormatCacheMemory":
        case "Cache/AnimationMeshCacheMemory":
        case "Cache/StaticMeshCacheMemory":
        case "Cache/SharedTextureCacheMemory":
        case "Cache/SharedEffectTextureCacheMemory":
        case "Cache/SharedMapObjectTextureCacheMemory":
        case "Cache/Sample2DCacheMemory":
        case "Cache/Sample3DCacheMemory":
            if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out cacheSize) ||
                cacheSize < 4 * MiB || cacheSize > 128 * MiB || cacheSize % MiB != 0)
            {
                throw new FormatException("单项缓存超界：" + propertyKey);
            }
            return true;
        default:
            cacheSize = 0;
            return false;
        }
    }

    private static void ValidateScalarSetting(string propertyKey, string value)
    {
        switch (propertyKey)
        {
        case "Graphics/BackgroundLoadMipmap":
        case "preload/usemappreload":
        case "Physx/loadstaticobject":
            RequireAllowedValues(value, "布尔值不符合配置档规范。", "true");
            break;
        case "dev/useSendBackgroundThread":
            RequireAllowedValues(value, "布尔值不符合配置档规范：" + propertyKey, "true", "false");
            break;
        case "dev/emptyworkingset":
        case "Physx/enablevisualization":
        case "Effect/Debugging":
            RequireAllowedValues(value, "布尔值不符合配置档规范。", "false");
            break;
        case "Effect/UseParticleThread":
        case "preload/UseThread":
        case "preload/UseMaterialPreload":
        case "preload/FmodEventPreload":
            RequireAllowedValues(value, propertyKey, "0", "1");
            break;
        case "shadow/distance":
            RequireIntegerRange(value, propertyKey, 80, 400);
            break;
        case "Physx/timestepinverse":
            RequireIntegerRange(value, propertyKey, 30, 240);
            break;
        case "Physx/interation":
            RequireAllowedValues(value, propertyKey, "8", "10", "12", "16");
            break;
        case "Physx/gpuHeapSize":
            RequireAllowedValues(value, propertyKey, "32");
            break;
        case "Physx/hwPageMax":
            RequireAllowedValues(value, propertyKey, "256");
            break;
        case "Physx/hwConvexMax":
            RequireAllowedValues(value, propertyKey, "2048");
            break;
        default:
            throw new FormatException("预设包含未批准的系统节点：" + propertyKey);
        }
    }

    private static void RequireAllowedValues(string value, string error, params string[] allowed)
    {
        if (!OneOf(value, allowed))
        {
            throw new FormatException(error);
        }
    }

    private static void RequireIntegerRange(string value, string error, int minimum, int maximum)
    {
        int number;
        if (!int.TryParse(value, NumberStyles.None, CultureInfo.InvariantCulture, out number) ||
            number < minimum || number > maximum)
        {
            throw new FormatException(error);
        }
    }

    private static IEnumerable<XmlElement> Elements(XmlElement node)
    {
        foreach (XmlNode child in node.ChildNodes)
        {
            XmlElement element = child as XmlElement;
            if (element != null)
            {
                yield return element;
            }
        }
    }

    private static void ValidateOption(XmlElement option)
    {
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (XmlElement child in Elements(option))
        {
            string type = child.GetAttribute("type");
            string val = child.GetAttribute("value");
            if (!seen.Add(child.Name) || child.HasChildNodes || child.Attributes.Count != 2)
            {
                throw new FormatException("重复或无效的 Option 值。");
            }

            if (child.Name == "EnableOffScreenEffect")
            {
                if (type != "bool" || !OneOf(val, "true", "false"))
                {
                    throw new FormatException("Option 布尔值无效：" + child.Name);
                }

                continue;
            }
            string expected = "uint32";
            int min = 0, max = 1, value;
            switch (child.Name)
            {
            case "ForegroundMaxFrameRate":
                min = 20;
                max = 360;
                expected = "float";
                break;
            case "BackgroundMaxFrameRate":
                min = 10;
                max = 60;
                expected = "float";
                break;
            case "RenderingDistance":
                min = 100;
                max = 1000;
                expected = "float";
                break;
            case "StarFilterQuality":
            case "BloomQuality":
                max = 3;
                expected = "int32";
                break;
            case "LightMapQuality":
                max = 3;
                break;
            case "ObjectQuantity":
            case "EffectPerformance":
            case "TextureSize":
                max = 2;
                break;
            case "FXAAEnable":
            case "ShadowRendering":
            case "BlurEffect":
            case "RefreshRateLock":
            case "BackGlowEffect":
            case "DofEffect":
            case "DynamicLight":
            case "ClimateEffect":
            case "BillboardRendering":
                break;
            default:
                throw new FormatException("未批准的 Option 节点：" + child.Name);
            }
            if (type != expected ||
                !int.TryParse(val, NumberStyles.None, CultureInfo.InvariantCulture, out value) || value < min ||
                value > max)
            {
                throw new FormatException("Option 类型或取值超界：" + child.Name);
            }
        }
    }

    public static XmlElement Child(XmlElement parent, string name, bool create)
    {
        XmlElement found = null;
        foreach (XmlElement element in Elements(parent))
        {
            if (!string.Equals(element.Name, name, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            if (found != null)
            {
                throw new FormatException("原文件有重名节点：" + name);
            }

            found = element;
        }
        if (found == null && create)
        {
            found = parent.OwnerDocument.CreateElement(name);
            parent.AppendChild(found);
        }
        return found;
    }

    public static bool SetOption(XmlElement parent, string name, string kind, string val)
    {
        XmlElement child = Child(parent, name, true);
        if (child.GetAttribute("type") == kind && child.GetAttribute("value") == val)
        {
            return false;
        }

        child.SetAttribute("type", kind);
        child.SetAttribute("value", val);
        return true;
    }

    public bool ApplyOption(XmlElement target, LaunchOptions flags, int? matchedFps)
    {
        bool changed = false;
        if (Option != null)
        {
            foreach (XmlElement option in Elements(Option))
            {
                changed |=
                    SetOption(target, option.Name, option.GetAttribute("type"), option.GetAttribute("value"));
            }
        }

        if (matchedFps.HasValue)
        {
            changed |= SetOption(target, "ForegroundMaxFrameRate", "float",
                                 matchedFps.Value.ToString(CultureInfo.InvariantCulture));
        }

        if (flags.Fps != null)
        {
            changed |= SetOption(target, "ForegroundMaxFrameRate", "float", flags.Fps);
        }

        if (flags.RefreshLock != null)
        {
            changed |= SetOption(target, "RefreshRateLock", "uint32", flags.RefreshLock);
        }

        return changed;
    }

    private const string EcoVramDirectory = "fast_overlay_eco_vram";

    public static bool HasEcoVramOverlay(string root)
    {
        try
        {
            string folder = Path.Combine(root, EcoVramDirectory);
            string manifest = Path.Combine(folder, "eco_vram.manifest.json");
            return Directory.Exists(folder) &&
                   (File.GetAttributes(folder) & FileAttributes.ReparsePoint) == 0 && File.Exists(manifest) &&
                   (File.GetAttributes(manifest) & FileAttributes.ReparsePoint) == 0;
        }
        catch
        {
            return false;
        }
    }

    public string CreateSessionConfig(string source, string root, LaunchOptions flags, int? physxOverrideHz,
                                      string remoteHost, int wsPort, out bool ecoVramMounted,
                                      out string sessionWorldList)
    {
        ecoVramMounted = false;
        sessionWorldList = null;
        bool hasRemote = !string.IsNullOrEmpty(remoteHost);
        bool wantEcoVram = !flags.NoEcoVram && flags.Profile != LaunchOptions.Baseline &&
                           P9Adapter.Eco(flags.Profile) && HasEcoVramOverlay(root);
        if (System == null && flags.Profile != LaunchOptions.Baseline && !flags.UseFastOverlay &&
            !flags.Diagnostic && !physxOverrideHz.HasValue && !wantEcoVram && !hasRemote)
        {
            return null;
        }

        XmlDocument doc = ReadXml(source, 4 * MiB);
        XmlElement cfg = doc.DocumentElement;
        if (cfg == null || cfg.Name != "config")
        {
            throw new FormatException("原有 systemconfig.xml 不是有效 config。");
        }

        ApplySessionSystemValues(cfg, flags, physxOverrideHz);
        if (hasRemote)
        {
            ConfigureRemoteWorld(cfg, root, remoteHost, wsPort, out sessionWorldList);
        }
        ecoVramMounted = ApplySessionMounts(cfg, flags, wantEcoVram);
        ApplySessionLogging(cfg, flags);
        return WriteSessionConfig(root, doc);
    }

    private void ApplySessionSystemValues(XmlElement cfg, LaunchOptions flags, int? physxOverrideHz)
    {
        if (System != null)
        {
            foreach (XmlElement section in Elements(System))
            {
                XmlElement to = Child(cfg, section.Name, true);
                foreach (XmlElement val in Elements(section))
                {
                    Child(to, val.Name, true).SetAttribute("value", val.GetAttribute("value"));
                }
            }
        }

        if (physxOverrideHz.HasValue && flags.Profile != LaunchOptions.Baseline)
        {
            XmlElement physx = Child(cfg, "Physx", true);
            Child(physx, "timestepinverse", true)
                .SetAttribute("value", physxOverrideHz.Value.ToString(CultureInfo.InvariantCulture));
        }
    }

    private static void ConfigureRemoteWorld(XmlElement cfg, string root, string remoteHost,
        int wsPort, out string sessionWorldList)
    {
        XmlElement gw = Child(cfg, "gateway", true);
        Child(gw, "ip", true).SetAttribute("value", remoteHost);
        XmlElement pub = Child(cfg, "publisher_tencent", false);
        if (pub != null)
        {
            Child(pub, "serverip", true).SetAttribute("value", remoteHost);
        }

        string wlName = ".p4-worldlist-" + Guid.NewGuid().ToString("N") + ".xml";
        string wlPath = Path.Combine(root, wlName);
        string wlXml = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n" + "<allm>\r\n" +
                       "  <WorldStatusServerList type=\"array\">\r\n" +
                       "    <item type=\"WorldStatusServiceInfo\">\r\n" +
                       "      <WorldNumber type=\"int\" value=\"1\" />\r\n" +
                       "      <WorldName type=\"wstring\" value=\"疾风之刃\" />\r\n" +
                       "      <WorldStatusServiceAddress type=\"wstring\" value=\"" + remoteHost + ":" +
                       wsPort.ToString(CultureInfo.InvariantCulture) + "\" />\r\n" + "    </item>\r\n" +
                       "  </WorldStatusServerList>\r\n" + "</allm>\r\n";
        File.WriteAllText(wlPath, wlXml, new UTF8Encoding(false));
        sessionWorldList = wlPath;
        XmlElement dev = Child(cfg, "dev", true);
        Child(dev, "worldlisturl", true).SetAttribute("value", wlName);
    }

    private static bool ApplySessionMounts(XmlElement cfg, LaunchOptions flags, bool wantEcoVram)
    {
        XmlElement resource = Child(cfg, "resource", false);
        if (resource != null && (flags.Profile == LaunchOptions.Baseline || flags.UseFastOverlay))
        {
            XmlElement previous = Child(resource, "path_6", false);
            if (previous != null)
            {
                string value = previous.GetAttribute("value");
                if (!OneOf(value, "", "fast_overlay", FastDirectory))
                {
                    throw new FormatException("path_6 已被自定义挂载占用；不会覆盖用户原有资源。");
                }

                resource.RemoveChild(previous);
            }
            if (flags.UseFastOverlay)
            {
                Child(resource, "path_6", true).SetAttribute("value", FastDirectory);
            }
        }
        else if (flags.UseFastOverlay)
        {
            throw new FormatException("原配置没有资源挂载区。");
        }

        if (resource != null && wantEcoVram)
        {
            XmlElement prev8 = Child(resource, "path_8", false);
            if (prev8 == null || OneOf(prev8.GetAttribute("value"), "", EcoVramDirectory))
            {
                Child(resource, "path_8", true).SetAttribute("value", EcoVramDirectory);
                return true;
            }
        }
        return false;
    }

    private static void ApplySessionLogging(XmlElement cfg, LaunchOptions flags)
    {
        if (flags.Diagnostic)
        {
            XmlElement logging = Child(cfg, "logging", true);
            Child(logging, "enable", true).SetAttribute("value", "true");
            Child(logging, "debuglogenable", true).SetAttribute("value", "true");
            Child(logging, "debuglogfilebasename_client", true).SetAttribute("value", flags.DiagnosticFile);
            // Never turn on packet or UI tracing that could include sensitive data.
        }
        else
        {
            XmlElement logging = Child(cfg, "logging", false);
            if (logging != null)
            {
                // Prevent disk log flushes from stalling the DX9 render thread in normal play.
                Child(logging, "enable", true).SetAttribute("value", "false");
                Child(logging, "debuglogenable", true).SetAttribute("value", "false");
                Child(logging, "uidebuglogenable", true).SetAttribute("value", "false");
                Child(logging, "uilogenable", true).SetAttribute("value", "false");
            }
        }
    }

    private static string WriteSessionConfig(string root, XmlDocument doc)
    {
        string path = Path.Combine(root, ".p4-session-" + Guid.NewGuid().ToString("N") + ".xml");
        try
        {
            using (FileStream stream =
                       new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                doc.Save(stream);
            }

            return path;
        }
        catch
        {
            if (File.Exists(path))
            {
                File.Delete(path);
            }
            throw;
        }
    }

    private static void VerifyFastOverlay(string root)
    {
        string folder = Path.Combine(root, FastDirectory);
        if (Directory.Exists(folder) && (File.GetAttributes(folder) & FileAttributes.ReparsePoint) != 0)
        {
            throw new IOException("优化覆盖层不能是重解析点。");
        }

        string list = Path.Combine(folder, "fast_overlay.files.sha256");
        if (!File.Exists(list) || new FileInfo(list).Length > 16384 ||
            (File.GetAttributes(list) & FileAttributes.ReparsePoint) != 0)
        {
            throw new IOException("优化覆盖层未生成或清单无效。");
        }

        HashSet<string> seen = new HashSet<string>(StringComparer.Ordinal);
        foreach (string line in File.ReadAllLines(list, Encoding.ASCII))
        {
            Match checksumEntry = Regex.Match(line, "^([0-9a-f]{64})  (.+)$", RegexOptions.CultureInvariant);
            if (!checksumEntry.Success || !SupportedFastPaths.Contains(checksumEntry.Groups[2].Value) ||
                !seen.Add(checksumEntry.Groups[2].Value))
            {
                throw new FormatException("优化覆盖层清单有重复或非授权路径。");
            }

            string fullPath = folder;
            foreach (string part in checksumEntry.Groups[2].Value.Split('/'))
            {
                fullPath = Path.Combine(fullPath, part);
                if ((File.GetAttributes(fullPath) & FileAttributes.ReparsePoint) != 0)
                {
                    throw new IOException("禁止链接型覆盖文件。");
                }
            }
            if (new FileInfo(fullPath).Length > 96L * MiB)
            {
                throw new IOException("优化覆盖文件超过大小限制。");
            }

            using (SHA256 hash = SHA256.Create())
            {
                using (FileStream stream = File.OpenRead(fullPath))
                {
                    string got =
                        BitConverter.ToString(hash.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
                    if (got != checksumEntry.Groups[1].Value)
                    {
                        throw new IOException("优化覆盖文件未通过哈希校验。");
                    }
                }
            }
        }
        if (!seen.Contains("PerformanceStateReferenceTable.xml") || !seen.Contains("DefaultHigh.xml") ||
            !seen.Contains("DefaultMedium.xml") || !seen.Contains("DefaultLow.xml") ||
            seen.Contains("Database/FontConfig.txt") != seen.Contains("Database/FontConfig_zh-Hans.txt"))
        {
            throw new FormatException("优化覆盖层缺少配对资源或预设。");
        }

        // A verified list alone must not silently allow an unrelated file to win path_6 lookup.
        foreach (string entry in Directory.GetFileSystemEntries(folder))
        {
            string name = Path.GetFileName(entry);
            if ((File.GetAttributes(entry) & FileAttributes.ReparsePoint) != 0)
            {
                throw new IOException("拒绝链接型覆盖层条目。");
            }

            if (Directory.Exists(entry))
            {
                if (name != "Database")
                {
                    throw new IOException("覆盖层存在未声明的目录。");
                }

                foreach (string child in Directory.GetFileSystemEntries(entry))
                {
                    if (Directory.Exists(child) || !seen.Contains("Database/" + Path.GetFileName(child)) ||
                        (File.GetAttributes(child) & FileAttributes.ReparsePoint) != 0)
                    {
                        throw new IOException("覆盖层存在未声明的条目。");
                    }
                }
            }
            else if (name != "fast_overlay.files.sha256" && name != "fast_overlay.manifest.json" &&
                     !seen.Contains(name))
            {
                throw new IOException("覆盖层存在未声明的文件。");
            }
        }
    }
}

internal sealed class FileCacheWarmer : IDisposable
{
    private readonly Queue<Work> jobs = new Queue<Work>();
    private readonly Thread[] threads;
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private volatile bool stopped;
    private long readBytes;
    private int completeFiles;

    private sealed class Work
    {
        public string Path;
        public long Bytes;
    }

    private readonly ThermalMonitor thermal;
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentThread();
    [DllImport("kernel32.dll")]
    private static extern bool SetThreadPriority(IntPtr thread, int mode);
    private static IEnumerable<string> Indexed(string baseDir, string root)
    {
        string path = Path.Combine(baseDir, "p9_warmup_paths.txt");
        if (!File.Exists(path) || (File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0 ||
            new FileInfo(path).Length > 4 * 1024 * 1024)
        {
            yield break;
        }

        string prefix = root.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        int count = 0;
        foreach (string line in File.ReadLines(path))
        {
            if (++count > 20000)
            {
                yield break;
            }

            if (!Regex.IsMatch(line, @"^[\w /.-]{1,224}\.(?:dds|mesh|exportedmap|modelinfo)$",
                               RegexOptions.IgnoreCase | RegexOptions.CultureInvariant) ||
                line.Contains("..") || line.StartsWith("/"))
            {
                continue;
            }

            string file = Path.GetFullPath(Path.Combine(root, line));
            if (file.Length > 250 || !file.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            {
                continue;
            }

            bool safe = true;
            for (string parent = Path.GetDirectoryName(file); !String.IsNullOrEmpty(parent);
                 parent = Path.GetDirectoryName(parent))
            {
                if (!Directory.Exists(parent) ||
                    (File.GetAttributes(parent) & FileAttributes.ReparsePoint) != 0)
                {
                    safe = false;
                    break;
                }
                if (String.Equals(root, parent, StringComparison.OrdinalIgnoreCase))
                {
                    break;
                }
            }
            if (safe)
            {
                yield return file;
            }
        }
    }
    public FileCacheWarmer(string baseDir, bool fast, int budgetMiB, ThermalMonitor sensor)
    {
        string resource = Path.GetFullPath(Path.Combine(baseDir, "..", "Resource"));
        thermal = sensor;
        string root = Path.GetPathRoot(resource);
        if (budgetMiB <= 0 || string.IsNullOrEmpty(root) || root.StartsWith(@"\\", StringComparison.Ordinal) ||
            new DriveInfo(root).DriveType == DriveType.Network)
        {
            threads = new Thread[0];
            return;
        }
        string overlay = Path.Combine(baseDir, fast ? "fast_overlay_p4" : "fast_overlay");
        string database = Path.Combine(resource, "Common", "Database");
        string apple = Path.Combine(resource, "AppleMain");
        string[] keys = { Pick(Path.Combine(overlay, "PerformanceStateReferenceTable.xml"),
                               Path.Combine(apple, "PerformanceStateReferenceTable.xml")),
                          Path.Combine(database, "ActionList.xml"),
                          Path.Combine(database, "ItemList.xml"),
                          Pick(Path.Combine(overlay, "Database", "FontConfig_zh-Hans.txt"),
                               Path.Combine(database, "FontConfig_zh-Hans.txt")),
                          Pick(Path.Combine(apple, "UI2", "main.swf"), Path.Combine(apple, "main.swf"),
                               Path.Combine(baseDir, "main.swf")),
                          Pick(Path.Combine(overlay, "Database", "FontConfig.txt"),
                               Path.Combine(database, "FontConfig.txt")),
                          Path.Combine(database, "DBList.xml") };
        long budget = P9Adapter.Warmup(budgetMiB) * 1024L * 1024L;
        var items = new List<string>(keys);
        try
        {
            items.AddRange(Indexed(baseDir, resource));
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Warmup);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Warmup);
        }
        HashSet<string> seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (string path in items)
        {
            if (budget <= 0 || path == null || !seen.Add(path))
            {
                continue;
            }

            try
            {
                FileInfo info = new FileInfo(path);
                if (!info.Exists || (info.Attributes & FileAttributes.ReparsePoint) != 0)
                {
                    continue;
                }

                long bytesToRead = Math.Min(budget, Math.Min(info.Length, 40L * 1024 * 1024));
                if (bytesToRead > 0)
                {
                    jobs.Enqueue(new Work { Path = path, Bytes = bytesToRead });
                    budget -= bytesToRead;
                }
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.Warmup);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.Warmup);
            }
        }
        threads = new Thread[Math.Min(1, jobs.Count)];
        for (int workerIndex = 0; workerIndex < threads.Length; workerIndex++)
        {
            threads[workerIndex] = new Thread(Run);
            threads[workerIndex].IsBackground = true;
            threads[workerIndex].Priority = ThreadPriority.BelowNormal;
            threads[workerIndex].Start();
        }
    }

    private static string Pick(params string[] paths)
    {
        foreach (string path in paths)
        {
            if (File.Exists(path))
            {
                return path;
            }
        }

        return null;
    }

    private void Run()
    {
        bool background = NativeMethods.IsVistaOrLater() && SetThreadPriority(GetCurrentThread(), 0x00010000);
        try
        {
            RunSequential();
        }
        finally
        {
            if (background)
            {
                SetThreadPriority(GetCurrentThread(), 0x00020000);
            }
        }
    }

    private void RunSequential()
    {
        byte[] buffer = new byte[1024 * 1024];
        while (!stopped && thermal.Level < 2 && clock.ElapsedMilliseconds < 9000)
        {
            Work work;
            lock (jobs)
            {
                if (jobs.Count == 0)
                {
                    return;
                }
                work = jobs.Dequeue();
            }
            try
            {
                ReadWarmupFile(work, buffer);
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.FileRead);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.FileRead);
            }
        }
    }

    private void ReadWarmupFile(Work work, byte[] buffer)
    {
        using (FileStream stream = new FileStream(work.Path, FileMode.Open, FileAccess.Read,
                                                  FileShare.ReadWrite | FileShare.Delete, buffer.Length,
                                                  FileOptions.SequentialScan))
        {
            long left = work.Bytes;
            while (left > 0 && !stopped && thermal.Level < 2 && clock.ElapsedMilliseconds < 9000)
            {
                int bytesRead = stream.Read(buffer, 0, (int)Math.Min(buffer.Length, left));
                if (bytesRead == 0)
                {
                    break;
                }

                left -= bytesRead;
                if (thermal.Level == 1)
                {
                    Thread.Sleep(10);
                }

                Interlocked.Add(ref readBytes, bytesRead);
            }
            if (left == 0)
            {
                Interlocked.Increment(ref completeFiles);
            }
        }
    }

    public void Stop(LaunchTrace trace)
    {
        stopped = true;
        trace.Mark("warmup_bytes", Interlocked.Read(ref readBytes));
        trace.Mark("warmup_completed_files", Interlocked.CompareExchange(ref completeFiles, 0, 0));
    }

    public void Dispose()
    {
        stopped = true;
        foreach (Thread thread in threads)
        {
            thread.Join(100);
        }
    }
}

// 只在发生回退时计次。单独呈现配置恢复问题，不能把未恢复误报为已处理。
// 线程与界面均只记录固定类别；不传递路径、异常正文、主机名或账号信息。
internal enum FallbackKind
{
    Environment,
    Display,
    Replace,
    Recovery,
    Scheduling,
    Clock,
    Warmup,
    FileRead,
    Configuration,
    Capability,
    Output,
    Closing,
    ProcessView,
    Count
}

internal static class FallbackJournal
{
    private static readonly long[] Counts = new long[(int)FallbackKind.Count];

    internal static void Observe(FallbackKind kind)
    {
        int index = (int)kind;
        if (index < 0 || index >= Counts.Length)
        {
            throw new ArgumentOutOfRangeException("kind");
        }
        Interlocked.Increment(ref Counts[index]);
    }

    private static void Append(StringBuilder target, FallbackKind kind, string label)
    {
        long count = Interlocked.Read(ref Counts[(int)kind]);
        if (count > 0)
        {
            target.Append("\r\n").Append(label).Append("：").Append(count.ToString(CultureInfo.InvariantCulture));
        }
    }

    internal static string ActiveRows()
    {
        var target = new StringBuilder();
        Append(target, FallbackKind.Environment, "系统及硬件信息");
        Append(target, FallbackKind.Display, "界面控制");
        Append(target, FallbackKind.Replace, "配置写入回退");
        Append(target, FallbackKind.Recovery, "备份保留或未能恢复");
        Append(target, FallbackKind.Scheduling, "调度及前后台切换");
        Append(target, FallbackKind.Clock, "定时器申请或释放");
        Append(target, FallbackKind.Warmup, "预热目录或队列");
        Append(target, FallbackKind.FileRead, "预热文件读取");
        Append(target, FallbackKind.Configuration, "本地端口读取或主机选项保存");
        Append(target, FallbackKind.Capability, "可选能力检测");
        Append(target, FallbackKind.Output, "输出或内存监测");
        Append(target, FallbackKind.Closing, "会话关闭与资源释放");
        Append(target, FallbackKind.ProcessView, "活动窗口查询");
        return target.ToString();
    }
}

// 【模块职责】统计可选本机界面与诊断回退，不收集路径、内容或异常。
// 【上游入口与下游输出】固定异常分支累加；仅经用户主动打开的托盘诊断显示。
// 【线程模型与不变量】原子长整型，正常路径无额外 I/O。
// 【安全修改指南】禁止从此处调用日志、文件系统、网络或底层诊断。
internal static class LocalFallbackDiagnostics
{
    private static long iconLoadCount;
    internal static void iconLoad()
    {
        Interlocked.Increment(ref iconLoadCount);
    }

    private static long imageLoadCount;
    internal static void imageLoad()
    {
        Interlocked.Increment(ref imageLoadCount);
    }

    private static long trayCreateCount;
    internal static void trayCreate()
    {
        Interlocked.Increment(ref trayCreateCount);
    }

    private static long openLogFolderCount;
    internal static void openLogFolder()
    {
        Interlocked.Increment(ref openLogFolderCount);
    }

    private static long crashHintIoCount;
    internal static void crashHintIo()
    {
        Interlocked.Increment(ref crashHintIoCount);
    }

    private static long crashHintPermissionCount;
    internal static void crashHintPermission()
    {
        Interlocked.Increment(ref crashHintPermissionCount);
    }

    private static long dpiReadCount;
    internal static void dpiRead()
    {
        Interlocked.Increment(ref dpiReadCount);
    }

    private static long displayListCount;
    internal static void displayList()
    {
        Interlocked.Increment(ref displayListCount);
    }

    private static long displayCheckCount;
    internal static void displayCheck()
    {
        Interlocked.Increment(ref displayCheckCount);
    }

    private static string Count(ref long counter)
    {
        return Interlocked.Read(ref counter).ToString(CultureInfo.InvariantCulture);
    }

    internal static string Summary()
    {
        return "图标载入：" + Count(ref iconLoadCount) + "\r\n" +
            "启动画片载入：" + Count(ref imageLoadCount) + "\r\n" +
            "托盘创建：" + Count(ref trayCreateCount) + "\r\n" +
            "诊断目录打开：" + Count(ref openLogFolderCount) + "\r\n" +
            "本地崩溃提示写入：" + Count(ref crashHintIoCount) + "\r\n" +
            "本地崩溃提示权限：" + Count(ref crashHintPermissionCount) + "\r\n" +
            "窗口 DPI 取值：" + Count(ref dpiReadCount) + "\r\n" +
            "显示模式枚举：" + Count(ref displayListCount) + "\r\n" +
            "显示模式核对：" + Count(ref displayCheckCount) + FallbackJournal.ActiveRows();
    }
}

internal static class Program
{
    private static readonly int[] DefaultServerPorts = new int[] { 23331, 23332, 23333 };

    private static int[] ReadServerPorts(string baseDir)
    {
        int game = DefaultServerPorts[0];
        int gateway = DefaultServerPorts[1];
        int ws = DefaultServerPorts[2];
        string cfg = Path.Combine(baseDir, @"ser\config.properties");
        if (File.Exists(cfg))
        {
            try
            {
                foreach (string raw in File.ReadAllLines(cfg, Encoding.UTF8))
                {
                    ApplyServerPort(raw, ref game, ref gateway, ref ws);
                }
            }
            catch (IOException)
            {
                FallbackJournal.Observe(FallbackKind.Configuration);
            }
            catch (UnauthorizedAccessException)
            {
                FallbackJournal.Observe(FallbackKind.Configuration);
            }
        }
        return new int[] { game, gateway, ws };
    }

    private static void ApplyServerPort(string raw, ref int game, ref int gateway, ref int ws)
    {
        string line = raw.Trim();
        if (line.Length == 0 || line.StartsWith("#", StringComparison.Ordinal))
        {
            return;
        }

        int separator = line.IndexOf('=');
        if (separator <= 0)
        {
            return;
        }

        string key = line.Substring(0, separator).Trim();
        int port;
        if (!int.TryParse(line.Substring(separator + 1).Trim(), NumberStyles.None,
                          CultureInfo.InvariantCulture, out port) ||
            port < 1 || port > 65535)
        {
            return;
        }

        if (key == "port.game")
        {
            game = port;
        }

        else if (key == "port.gateway")
        {
            gateway = port;
        }

        else if (key == "port.worldstatus")
        {
            ws = port;
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\', '/');
        try
        {
            if (args.Length == 3 && args[0] == "--p9-frame-report")
            {
                return ThermalMonitor.FrameReport(args[1], args[2]);
            }

            LaunchOptions flags = LaunchOptions.Parse(args, baseDir);
            if (flags.P6Health)
            {
                if (flags.P6Combo != null || flags.RepairOnly || flags.SelfTest)
                {
                    return 9;
                }

                try
                {
                    return RunP6Health(baseDir, flags);
                }
                catch (IOException)
                {
                    return 9;
                }
                catch (UnauthorizedAccessException)
                {
                    return 9;
                }
            }
            if (flags.P6Combo != null)
            {
                return RunP6Combo(baseDir, flags);
            }

            if (!string.IsNullOrEmpty(flags.CompatReportOut))
            {
                return RunCompatReport(baseDir, flags);
            }

            if (!string.IsNullOrEmpty(flags.PerfDiagnoseOut))
            {
                return RunPerfDiagnose(baseDir, flags);
            }

            if (flags.SelfTest)
            {
                return RunSelfTest(baseDir, flags.SelfTestOut);
            }

            return RunWithDesktop(baseDir, flags);
        }
        catch (Exception error)
        {
            ShowError("启动器设置或参数无效：\r\n" + error.Message);
            return 9;
        }
    }

    private static int RunWithDesktop(string root, LaunchOptions flags)
    {
        if (NativeMethods.IsVistaOrLater())
        {
            try
            {
                NativeMethods.SetProcessDPIAware();
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Display);
            }
        }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        using (LaunchTrace trace = new LaunchTrace(flags.TracePath))
        {
            return Launch(root, flags, trace);
        }
    }

    private static int RunP6Combo(string root, LaunchOptions flags)
    {
        if (!LaunchOptions.IsP6Profile(flags.Profile))
        {
            throw new ArgumentException("Choose one of the four P6 profiles with --profile.");
        }

        string script = Path.Combine(root, "tools", "p6-combo.ps1");
        if (!File.Exists(script))
        {
            throw new FileNotFoundException("P6 preset adapter is missing.", script);
        }

        string system = Environment.GetFolderPath(Environment.SpecialFolder.System);
        string ps = Path.Combine(system, @"WindowsPowerShell\v1.0\powershell.exe");
        ProcessStartInfo start = new ProcessStartInfo(ps);
        start.UseShellExecute = false;
        start.Arguments =
            "-NoProfile -File \"" + script + "\" -Action " + flags.P6Combo + " -Profile " + flags.Profile;
        using (Process proc = Process.Start(start))
        {
            if (proc == null)
            {
                return 8;
            }

            proc.WaitForExit();
            return proc.ExitCode;
        }
    }

    private static bool CheckPhysicsFiles(string root, LaunchTrace trace)
    {
        bool complete = true;
        foreach (PhysicsModule module in ReadPhysicsFiles(root))
        {
            if (!module.ReleaseBytes.HasValue || module.ReleaseBytes.Value == 0)
            {
                complete = false;
            }

            if (trace != null && module.CheckedFiles.Count != 0)
            {
                trace.Mark("physx_checked_sibling");
            }
        }
        return complete;
    }

    private sealed class PhysicsModule
    {
        public string Name;
        public long? ReleaseBytes;
        public readonly List<string> CheckedFiles = new List<string>();
    }

    private static IEnumerable<PhysicsModule> ReadPhysicsFiles(string root)
    {
        foreach (string name in new string[] { "PhysXCore", "PhysXLoader", "PhysXCooking", "NxCharacter" })
        {
            FileInfo fileInfo = new FileInfo(Path.Combine(root, name + ".dll"));
            PhysicsModule module =
                new PhysicsModule { Name = name + ".dll",
                                    ReleaseBytes = fileInfo.Exists ? (long?)fileInfo.Length : null };
            foreach (string suffix in new string[] { "CHECKED.dll", "_CHECKED.dll" })
            {
                if (File.Exists(Path.Combine(root, name + suffix)))
                {
                    module.CheckedFiles.Add(name + suffix);
                }
            }

            yield return module;
        }
    }

    // Read-only PE32 header inspection. Null means no trusted x86 header, not "non-LAA".
    private static bool? ReadPe32Laa(string file)
    {
        try
        {
            using (BinaryReader reader = new BinaryReader(File.OpenRead(file)))
            {
                if (reader.BaseStream.Length < 64 || reader.ReadUInt16() != 0x5A4D)
                {
                    return null;
                }

                reader.BaseStream.Position = 60;
                uint off = reader.ReadUInt32();
                if (off < 64 || off > reader.BaseStream.Length - 26)
                {
                    return null;
                }

                reader.BaseStream.Position = off;
                if (reader.ReadUInt32() != 0x00004550 || reader.ReadUInt16() != 0x014C)
                {
                    return null;
                }

                reader.BaseStream.Position = off + 20;
                ushort optionalSize = reader.ReadUInt16();
                ushort traits = reader.ReadUInt16();
                if (optionalSize < 2 || off + 24L + optionalSize > reader.BaseStream.Length ||
                    reader.ReadUInt16() != 0x10B)
                {
                    return null;
                }

                return (traits & 0x0020) != 0;
            }
        }
        catch (IOException)
        {
            return null;
        }
        catch (UnauthorizedAccessException)
        {
            return null;
        }
    }

    private static bool ProfileIsValid(string root, LaunchOptions flags)
    {
        try
        {
            ProfileSettings.Read(root, flags);
            return true;
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
        catch (FormatException)
        {
            return false;
        }
        catch (XmlException)
        {
            return false;
        }
    }

    private static string JsonBool(bool value)
    {
        return value ? "true" : "false";
    }

    private static string JsonStrings(IEnumerable<string> values)
    {
        List<string> parts = new List<string>();
        foreach (string value in values)
        {
            // This helper is only used with validated profile names and fixed module suffixes.
            if (!Regex.IsMatch(value, "^[A-Za-z0-9_.-]+$"))
            {
                throw new FormatException("invalid diagnostic label");
            }

            parts.Add("\"" + value + "\"");
        }
        return "[" + string.Join(", ", parts.ToArray()) + "]";
    }

    private static void WriteP6Health(string output, string profile, bool selectedValid, bool complete,
                                      bool? laa, List<string> profiles, List<string> invalidProfiles,
                                      List<PhysicsModule> modules, bool debug)
    {
        // Use a fresh path. A diagnostic flag must not be able to overwrite option.xml or a saved report.
        using (StreamWriter writer = new StreamWriter(
                   new FileStream(output, FileMode.CreateNew, FileAccess.Write), new UTF8Encoding(false)))
        {
            writer.WriteLine("{");
            writer.WriteLine("  \"p6_health\": true,");
            writer.WriteLine("  \"selected_profile\": \"{0}\",", profile);
            writer.WriteLine("  \"selected_profile_valid\": {0},", JsonBool(selectedValid));
            writer.WriteLine("  \"installed_p6_profiles\": {0},", JsonStrings(profiles));
            writer.WriteLine("  \"invalid_p6_profiles\": {0},", JsonStrings(invalidProfiles));
            writer.WriteLine("  \"client_pe32_x86\": {0},", laa.HasValue ? "true" : "null");
            writer.WriteLine("  \"client_large_address_aware\": {0},",
                             laa.HasValue ? JsonBool(laa.Value) : "null");
            long limit = laa == true && Environment.Is64BitOperatingSystem ? 4294967296L : 2147483648L;
            writer.WriteLine("  \"nominal_virtual_address_limit_bytes\": {0},",
                             laa.HasValue ? limit.ToString(CultureInfo.InvariantCulture) : "null");
            writer.WriteLine("  \"physx_release_complete\": {0},", JsonBool(complete));
            writer.WriteLine("  \"physx_checked_coexists\": {0},", JsonBool(debug));
            writer.WriteLine("  \"physx_modules\": [");
            for (int moduleIndex = 0; moduleIndex < modules.Count; moduleIndex++)
            {
                PhysicsModule module = modules[moduleIndex];
                writer.WriteLine("    {{\"name\":\"{0}\",\"release_exists\":{1},\"release_bytes\":{2}," +
                                     "\"checked_siblings\":{3}}}{4}",
                                 module.Name, JsonBool(module.ReleaseBytes.HasValue),
                                 module.ReleaseBytes.HasValue
                                     ? module.ReleaseBytes.Value.ToString(CultureInfo.InvariantCulture)
                                     : "null",
                                 JsonStrings(module.CheckedFiles), moduleIndex + 1 < modules.Count ? "," : "");
            }
            writer.WriteLine("  ],");
            writer.WriteLine("  \"dll_scope\": \"presence and length only; runtime loading not tested\"");
            writer.WriteLine("}");
        }
    }

    private static int RunP6Health(string root, LaunchOptions flags)
    {
        bool selectedValid = ProfileIsValid(root, flags);
        List<PhysicsModule> modules = new List<PhysicsModule>(ReadPhysicsFiles(root));
        bool complete =
            modules.TrueForAll(module => module.ReleaseBytes.HasValue && module.ReleaseBytes.Value > 0);
        if (!string.IsNullOrEmpty(flags.SelfTestOut))
        {
            List<string> profiles = new List<string>(), invalidProfiles = new List<string>();
            foreach (string name in LaunchOptions.P6Profiles())
            {
                if (!File.Exists(Path.Combine(root, "profiles", "p6", name + ".xml")))
                {
                    continue;
                }

                if (ProfileIsValid(root, new LaunchOptions { Profile = name }))
                {
                    profiles.Add(name);
                }

                else
                {
                    invalidProfiles.Add(name);
                }
            }
            bool? laa = ReadPe32Laa(Path.Combine(root, "JFZR.exe"));
            bool debug =
                modules.Exists(module => module.ReleaseBytes.HasValue && module.CheckedFiles.Count > 0);
            WriteP6Health(flags.SelfTestOut, flags.Profile, selectedValid, complete, laa, profiles,
                          invalidProfiles, modules, debug);
        }
        if (!selectedValid)
        {
            return 9;
        }
        else
        {
            if (complete)
            {
                return 0;
            }
            else
            {
                return 7;
            }
        }
    }

    private static string ReadPeSubsystem(string file)
    {
        try
        {
            if (!File.Exists(file))
            {
                return "missing";
            }

            using (BinaryReader reader = new BinaryReader(File.OpenRead(file)))
            {
                if (reader.BaseStream.Length < 64 || reader.ReadUInt16() != 0x5A4D)
                {
                    return "invalid";
                }

                reader.BaseStream.Position = 60;
                uint off = reader.ReadUInt32();
                if (off < 64 || off + 80 > reader.BaseStream.Length)
                {
                    return "invalid";
                }

                reader.BaseStream.Position = off;
                if (reader.ReadUInt32() != 0x00004550)
                {
                    return "invalid";
                }

                ushort machine = reader.ReadUInt16();
                reader.BaseStream.Position = off + 24 + 48;
                ushort subMaj = reader.ReadUInt16();
                ushort subMin = reader.ReadUInt16();
                string arch;
                if (machine == 0x014C)
                {
                    arch = "x86";
                }
                else
                {
                    if (machine == 0x8664)
                    {
                        arch = "x64";
                    }
                    else
                    {
                        arch = "other";
                    }
                };
                return arch + "_subsys_" + subMaj + "." + subMin;
            }
        }
        catch
        {
            return "error";
        }
    }

    private static int RunCompatReport(string root, LaunchOptions flags)
    {
        int maj, min, bld;
        NativeMethods.GetTrueWindowsVersion(out maj, out min, out bld);
        bool is64 = Environment.Is64BitOperatingSystem;
        bool localJavaOk = NativeMethods.SupportsLocalBundledJava();
        bool zgcOk = NativeMethods.SupportsZgcOnWindows();
        bool ecoServer = P9Adapter.Eco(flags.Profile);
        string selectedGc;
        if (!localJavaOk)
        {
            selectedGc = "remote_server_only";
        }
        else
        {
            if (ecoServer)
            {
                selectedGc = "SerialGC";
            }
            else
            {
                if (zgcOk)
                {
                    selectedGc = "ZGC";
                }
                else
                {
                    selectedGc = "G1GC_Win7_Win8_Safe";
                }
            }
        };
        string serBin = Path.Combine(root, @"ser\runtime\bin");
        bool ucrtBundled = File.Exists(Path.Combine(serBin, "ucrtbase.dll")) &&
                           File.Exists(Path.Combine(serBin, "vcruntime140.dll"));
        bool clientDllsBundled = File.Exists(Path.Combine(root, "d3dx9_43.dll")) &&
                                 File.Exists(Path.Combine(root, "XINPUT1_3.dll")) &&
                                 File.Exists(Path.Combine(root, "MSVCR100.dll")) &&
                                 File.Exists(Path.Combine(root, "PhysXLoader.dll"));
        string jfzrPe = ReadPeSubsystem(Path.Combine(root, "JFZR.exe"));
        string javaPe = ReadPeSubsystem(Path.Combine(serBin, "java.exe"));
        string uiFontName;
        using (Font uiFont = NativeMethods.PickUiFont(9.5f, FontStyle.Regular))
        {
            uiFontName = uiFont.Name;
        }

        uiFontName = Regex.Replace(uiFontName, "[^A-Za-z0-9 _.-]", "");

        string json =
            "{\r\n" +
            string.Format(
                CultureInfo.InvariantCulture,
                "  \"compat_report\": true,\r\n" + "  \"os_friendly\": \"{0}\",\r\n" +
                    "  \"os_major\": {1},\r\n" + "  \"os_minor\": {2},\r\n" + "  \"os_build\": {3},\r\n" +
                    "  \"os_64bit\": {4},\r\n" + "  \"clr_version\": \"{5}\",\r\n" + "  \"ram_mib\": {6},\r\n" +
                    "  \"ui_font\": \"{7}\",\r\n" + "  \"client_xp_compatible\": {8},\r\n" +
                    "  \"client_dlls_bundled\": {9},\r\n" + "  \"jfzr_pe\": \"{10}\",\r\n" +
                    "  \"local_java_supported_on_this_os\": {11},\r\n" + "  \"java_pe\": \"{12}\",\r\n" +
                    "  \"ucrt_bundled_for_win7\": {13},\r\n" + "  \"zgc_supported_on_this_os\": {14},\r\n" +
                    "  \"selected_server_gc\": \"{15}\",\r\n" +
                    "  \"win10_flip_upgrade_supported\": {16},\r\n" +
                    "  \"remote_server_configured\": \"{17}\"\r\n",
                NativeMethods.OsFriendlyName(), maj, min, bld, JsonBool(is64), Environment.Version.ToString(),
                P9Adapter.MemoryMiB(), uiFontName,
                JsonBool(jfzrPe.StartsWith("x86_subsys_5.", StringComparison.Ordinal) ||
                         jfzrPe.StartsWith("x86_subsys_4.", StringComparison.Ordinal)),
                JsonBool(clientDllsBundled), jfzrPe, JsonBool(localJavaOk), javaPe, JsonBool(ucrtBundled),
                JsonBool(zgcOk), selectedGc, JsonBool(NativeMethods.SupportsWin10FlipUpgrade()),
                string.IsNullOrEmpty(flags.RemoteServer) ? "local" : flags.RemoteServer) +
            "}\r\n";
        File.WriteAllText(flags.CompatReportOut, json, new UTF8Encoding(false));
        return 0;
    }

    private static string PromptRemoteServerHost(string currentHost, bool legacyOsNotice)
    {
        using (Form dlg = new Form())
        {
            dlg.Text = "《疾风之刃》服务器地址设置";
            dlg.FormBorderStyle = FormBorderStyle.FixedDialog;
            dlg.MaximizeBox = false;
            dlg.MinimizeBox = false;
            dlg.StartPosition = FormStartPosition.CenterScreen;
            dlg.ClientSize = new Size(460, legacyOsNotice ? 225 : 170);
            dlg.Font = NativeMethods.PickUiFont(9.5f, FontStyle.Regular);

            Label lbl = new Label();
            lbl.Left = 16;
            lbl.Top = 14;
            lbl.Width = 428;
            lbl.Height = legacyOsNotice ? 96 : 44;
            if (legacyOsNotice)
            {
                lbl.Text = "检测到当前为 " + NativeMethods.OsFriendlyName() +
                           (Environment.Is64BitOperatingSystem ? " (64位)" : " (32位)") + "。\r\n" +
                           ("客户端 JFZR.exe 可在本机原生流畅运行，但内置 64 位 Java 25 服务端需 64 位 " +
                            "Windows 7 SP1 及以上系统。\r\n") +
                           "请输入局域网/云端服务端 IP（如 192.168.1.100）直接联机开玩：";
            }
            else
            {
                lbl.Text = "输入局域网/远程服务器 IP（留空或填 127.0.0.1 恢复本机离线单机模式）：";
            }

            TextBox box = new TextBox();
            box.Left = 16;
            box.Top = legacyOsNotice ? 118 : 66;
            box.Width = 428;
            if (string.IsNullOrEmpty(currentHost))
            {
                if (legacyOsNotice)
                {
                    box.Text = "";
                }
                else
                {
                    box.Text = "127.0.0.1";
                }
            }
            else
            {
                box.Text = currentHost;
            }

            Button ok = new Button();
            ok.Text = "确定";
            ok.Left = 276;
            ok.Top = legacyOsNotice ? 168 : 114;
            ok.Width = 80;
            ok.DialogResult = DialogResult.OK;

            Button cancel = new Button();
            cancel.Text = "取消";
            cancel.Left = 364;
            cancel.Top = legacyOsNotice ? 168 : 114;
            cancel.Width = 80;
            cancel.DialogResult = DialogResult.Cancel;

            dlg.Controls.AddRange(new Control[] { lbl, box, ok, cancel });
            dlg.AcceptButton = ok;
            dlg.CancelButton = cancel;
            return dlg.ShowDialog() == DialogResult.OK ? box.Text.Trim() : null;
        }
    }

    private static int RunPerfDiagnose(string root, LaunchOptions flags)
    {
        int displayHz = P9Adapter.ActiveDisplayHz();
        bool battery = SystemInformation.PowerStatus.PowerLineStatus == PowerLineStatus.Offline;
        int ? targetFps, physxHz;
        P9Adapter.ResolveFrameTarget(flags.Profile, displayHz, battery, flags.Fps, flags.MatchMonitorHz,
                                     out targetFps, out physxHz);
        int physicalCores, logicalProcessors, gameMask, serverMask;
        P9Adapter.QueryCpuTopology(out physicalCores, out logicalProcessors);
        P9Adapter.ComputeAffinityMasks(physicalCores, logicalProcessors, out gameMask, out serverMask);

        var capabilities = ProbeDiagnosticCapabilities();
        string flipPref = NativeMethods.ReadWin11FlipPreference(Path.Combine(root, "JFZR.exe"));
        flipPref = Regex.Replace(flipPref, "[^A-Za-z0-9_=;.-]", "");

        List<string> validP9;
        List<string> invalidP9;
        CollectP9ProfileDiagnostics(root, out validP9, out invalidP9);
        bool ecoVramPresent = ProfileSettings.HasEcoVramOverlay(root);
        int warmupCount = CountWarmupPaths(root);
        string json =
            "{\r\n" +
            string.Format(
                CultureInfo.InvariantCulture,
                "  \"perf_diagnose\": true,\r\n" + "  \"selected_profile\": \"{0}\",\r\n" +
                    "  \"is_eco_profile\": {1},\r\n" + "  \"on_battery\": {2},\r\n" +
                    "  \"active_display_hz\": {3},\r\n" + "  \"match_monitor_hz\": {4},\r\n" +
                    "  \"resolved_target_fps\": {5},\r\n" + "  \"resolved_physx_hz\": {6},\r\n" +
                    "  \"physical_cores\": {7},\r\n" + "  \"logical_processors\": {8},\r\n" +
                    "  \"game_affinity_mask_hex\": \"0x{9:X}\",\r\n" +
                    "  \"server_affinity_mask_hex\": \"0x{10:X}\",\r\n" +
                    "  \"winmm_1ms_timer_ok\": {11},\r\n" + "  \"nt_half_ms_timer_ok\": {12},\r\n" +
                    "  \"nt_actual_resolution_100ns\": {13},\r\n" + "  \"power_throttling_api_ok\": {14},\r\n" +
                    "  \"memory_priority_api_ok\": {19},\r\n" + "  \"win11_flip_pref\": \"{20}\",\r\n" +
                    "  \"eco_vram_overlay_ready\": {15},\r\n" + "  \"warmup_paths_count\": {16},\r\n" +
                    "  \"valid_p9_profiles\": {17},\r\n" + "  \"invalid_p9_profiles\": {18}\r\n",
                flags.Profile, JsonBool(P9Adapter.Eco(flags.Profile)), JsonBool(battery), displayHz,
                JsonBool(flags.MatchMonitorHz),
                targetFps.HasValue ? targetFps.Value.ToString(CultureInfo.InvariantCulture) : "null",
                physxHz.HasValue ? physxHz.Value.ToString(CultureInfo.InvariantCulture) : "null", physicalCores,
                logicalProcessors, gameMask, serverMask, JsonBool(capabilities.Timer1Ms),
                JsonBool(capabilities.NtTimer), capabilities.NtActual100Ns, JsonBool(capabilities.PowerThrottle),
                JsonBool(ecoVramPresent), warmupCount,
                JsonStrings(validP9), JsonStrings(invalidP9), JsonBool(capabilities.MemoryPriority), flipPref) +
            "}\r\n";

        File.WriteAllText(flags.PerfDiagnoseOut, json, new UTF8Encoding(false));
        return invalidP9.Count == 0 ? 0 : 9;
    }

    private sealed class DiagnosticCapabilities
    {
        public bool Timer1Ms, NtTimer, PowerThrottle, MemoryPriority;
        public uint NtActual100Ns;
    }

    private static DiagnosticCapabilities ProbeDiagnosticCapabilities()
    {
        var capabilities = new DiagnosticCapabilities();
        try
        {
            if (NativeMethods.timeBeginPeriod(1) == 0)
            {
                capabilities.Timer1Ms = true;
                NativeMethods.timeEndPeriod(1);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        try
        {
            if (NativeMethods.NtSetTimerResolution(5000, true, out capabilities.NtActual100Ns) == 0)
            {
                capabilities.NtTimer = true;
                uint ignore;
                NativeMethods.NtSetTimerResolution(5000, false, out ignore);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        try
        {
            using (Process self = Process.GetCurrentProcess())
            {
                capabilities.PowerThrottle = NativeMethods.TrySetPowerThrottling(self.Handle, false);
                capabilities.MemoryPriority =
                    NativeMethods.TrySetMemoryPriority(self.Handle, NativeMethods.MEMORY_PRIORITY_NORMAL);
            }
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        return capabilities;
    }

    private static void CollectP9ProfileDiagnostics(string root, out List<string> validP9,
        out List<string> invalidP9)
    {
        validP9 = new List<string>();
        invalidP9 = new List<string>();
        foreach (string name in LaunchOptions.Names)
        {
            if (!LaunchOptions.IsP9Profile(name))
            {
                continue;
            }

            string profileFile = Path.Combine(root, "profiles", "p9", name + ".xml");
            if (!File.Exists(profileFile))
            {
                continue;
            }

            if (ProfileIsValid(root, new LaunchOptions { Profile = name }))
            {
                validP9.Add(name);
            }

            else
            {
                invalidP9.Add(name);
            }
        }

    }

    private static int CountWarmupPaths(string root)
    {
        bool warmupListPresent = File.Exists(Path.Combine(root, "p9_warmup_paths.txt"));
        int warmupCount = 0;
        if (warmupListPresent)
        {
            try
            {
                foreach (string line in File.ReadLines(Path.Combine(root, "p9_warmup_paths.txt")))
                {
                    if (!string.IsNullOrWhiteSpace(line))
                    {
                        warmupCount++;
                    }
                }
            }
            catch
            {
                FallbackJournal.Observe(FallbackKind.Capability);
            }
        }

        return warmupCount;
    }

    private static int Launch(string baseDir, LaunchOptions flags, LaunchTrace trace)
    {
        trace.Mark("launcher_start");
        ProfileSettings profile = ProfileSettings.Read(baseDir, flags);
        trace.Mark("adapter_profile_index", Array.IndexOf(LaunchOptions.Names, flags.Profile));
        trace.Mark("sequential_warmup_mib", profile.WarmupMiB);
        int activeHz = P9Adapter.ActiveDisplayHz();
        bool onBattery = SystemInformation.PowerStatus.PowerLineStatus == PowerLineStatus.Offline;
        int ? targetFps, physxHz;
        P9Adapter.ResolveFrameTarget(flags.Profile, activeHz, onBattery, flags.Fps, flags.MatchMonitorHz,
                                     out targetFps, out physxHz);
        if (flags.RepairOnly)
        {
            using (Process active = FindRunningGame(Path.Combine(baseDir, "JFZR.exe")))
            {
                if (active != null)
                {
                    throw new IOException("请先关闭当前本地客户端。");
                }
            }

            EnsureSafeOptionXml(Path.Combine(baseDir, "option.xml"), profile, flags, targetFps);
            return 0;
        }
        string gameExe = Path.Combine(baseDir, "JFZR.exe");
        if (LaunchOptions.IsP6Profile(flags.Profile) && !CheckPhysicsFiles(baseDir, trace))
        {
            ShowError("P6：未找到完整的本地 PhysX 依赖，请恢复原版文件，或使用原设置。");
            return 7;
        }
        var session = new LaunchSession(baseDir, flags, trace, profile, gameExe, activeHz,
                                        onBattery, targetFps, physxHz);
        int validation = session.ValidateBeforeLaunch();
        if (validation >= 0)
        {
            return validation;
        }

        bool createdNew;
        using (Mutex mutex = new Mutex(true, "Local\\KritikaOfflineLauncher_SingleInstance", out createdNew))
        {
            if (!createdNew)
            {
                return 0;
            }
            return session.Run();
        }
    }

    // This session owns only the processes and temporary files it creates.
    // Keep startup, monitoring and cleanup in order so a failed launch cannot stop a shared server.
    private sealed class LaunchSession
    {
        private readonly string baseDir, gameExe, configXml, optionXml, splashPng, iconIco, serverDirectory;
        private readonly string javaExe, serverJar, controlJson, logDir;
        private readonly LaunchOptions flags;
        private readonly LaunchTrace trace;
        private readonly ProfileSettings profile;
        private readonly int activeHz;
        private readonly bool onBattery;
        private readonly int? targetFps, physxHz;

        private bool startedServerByMe, isRemote;
        private int[] serverPorts;
        private string targetHost;
        private Process serverProc, gameProc;
        private StreamWriter consoleOut, consoleErr;
        private SplashForm splash;
        private FileCacheWarmer warmer;
        private ThermalMonitor thermal;
        private FramePacingGovernor governor;
        private NotifyIcon tray;
        private string sessionConfig, sessionWorldList;

        public LaunchSession(string baseDir, LaunchOptions flags, LaunchTrace trace, ProfileSettings profile,
            string gameExe, int activeHz, bool onBattery, int? targetFps, int? physxHz)
        {
            this.baseDir = baseDir;
            this.flags = flags;
            this.trace = trace;
            this.profile = profile;
            this.gameExe = gameExe;
            this.activeHz = activeHz;
            this.onBattery = onBattery;
            this.targetFps = targetFps;
            this.physxHz = physxHz;
            configXml = Path.Combine(baseDir, "systemconfig.xml");
            optionXml = Path.Combine(baseDir, "option.xml");
            splashPng = Path.Combine(baseDir, "KritikaSplash.png");
            iconIco = Path.Combine(baseDir, "Kritika.ico");
            serverDirectory = Path.Combine(baseDir, "ser");
            javaExe = Path.Combine(serverDirectory, @"runtime\bin\java.exe");
            serverJar = Path.Combine(serverDirectory, @"server-source\build\server.jar");
            controlJson = Path.Combine(serverDirectory, @"server-source\run\control.json");
            logDir = Path.Combine(serverDirectory, @"server-source\logs");
        }

        public int ValidateBeforeLaunch()
        {
            if (!File.Exists(gameExe))
            {
                ShowError("找不到游戏主程序 JFZR.exe：\r\n" + gameExe);
                return 1;
            }
            if (!File.Exists(configXml))
            {
                ShowError("找不到本地配置文件 systemconfig.xml：\r\n" + configXml);
                return 1;
            }

            // If JFZR.exe from this directory is already running, focus it instead of launching a duplicate.
            Process existingGame = FindRunningGame(gameExe);
            if (existingGame != null)
            {
                using (existingGame)
                {
                    FocusProcessWindow(existingGame);
                }

                trace.Mark("existing_client");
                return 0;
            }
            return -1;
        }

        public int Run()
        {
            thermal = new ThermalMonitor();
            try
            {
                if (!PrepareSplash())
                {
                    return 2;
                }
                StartWarmup();
                int serverStatus = EnsureServer();
                if (serverStatus != 0)
                {
                    return serverStatus;
                }
                PrepareGameConfiguration();
                if (!StartGame())
                {
                    return 5;
                }
                bool shown = WaitForGameWindow();
                FinishSplash();
                return WaitForGameExit(shown);
            }
            catch (Exception error)
            {
                CloseSplash(splash);
                ShowError("启动《疾风之刃》时发生异常：\r\n" + error.Message);
                return 9;
            }
            finally
            {
                Cleanup();
            }
        }

        private bool PrepareSplash()
        {
            // Show official splash immediately (<50ms) so double-clicking .lnk/.exe gives instant
            // visual feedback.
            splash = new SplashForm(splashPng, iconIco);
            targetHost = flags.RemoteServer;
            isRemote = !string.IsNullOrEmpty(targetHost);
            if (!isRemote && !NativeMethods.SupportsLocalBundledJava())
            {
                string entered = PromptRemoteServerHost("", true);
                if (string.IsNullOrEmpty(entered) || LaunchOptions.IsLocalHost(entered) ||
                    !LaunchOptions.IsValidHost(entered))
                {
                    return false;
                }
                try
                {
                    LaunchOptions.SaveServerHost(baseDir, entered);
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Configuration);
                }
                targetHost = entered;
                isRemote = true;
            }
            trace.Status(splash,
                         isRemote ? ("正在连接远程服务端 " + targetHost) : "正在检测本地服务端状态");
            splash.Show();
            Application.DoEvents();
            trace.Mark("server_probe");
            if (LaunchOptions.IsP9Profile(flags.Profile))
            {
                thermal.Start();
            }

            return true;
        }

        private void StartWarmup()
        {
            try
            {
                warmer = new FileCacheWarmer(baseDir, flags.UseFastOverlay, profile.WarmupMiB, thermal);
            }
            catch (IOException)
            {
                trace.Mark("warmup_unavailable");
            }
            catch (UnauthorizedAccessException)
            {
                trace.Mark("warmup_unavailable");
            }

        }

        private int EnsureServer()
        {
            serverPorts = ReadServerPorts(baseDir);
            if (isRemote)
            {
                return CheckRemoteServer();
            }
            if (IsServerReady("127.0.0.1", serverPorts))
            {
                return 0;
            }
            return StartLocalServer();
        }

        private int CheckRemoteServer()
        {
            if (!IsPortListening(targetHost, serverPorts[1]) &&
                !IsPortListening(targetHost, serverPorts[2]))
            {
                CloseSplash(splash);
                ShowError("无法连接远程服务端 " + targetHost + "（端口 " + serverPorts[1] + "/" +
                          serverPorts[2] + "）。\r\n" +
                          "请确认服务端已启动并放行防火墙，或在托盘菜单中重新设置服务器地址。");
                return 4;
            }
            return 0;
        }

        private int StartLocalServer()
        {
            if (!File.Exists(javaExe) || !File.Exists(serverJar))
            {
                CloseSplash(splash);
                ShowError("找不到本地服务端运行时或服务端程序：\r\n" + javaExe + "\r\n" + serverJar);
                return 2;
            }

            trace.Mark("server_start");
            trace.Status(splash, "正在启动《疾风之刃》本地服务端");
            Application.DoEvents();

            Directory.CreateDirectory(logDir);
            consoleOut =
                new StreamWriter(Path.Combine(logDir, "console.log"), false, new UTF8Encoding(false));
            consoleOut.AutoFlush = true;
            consoleErr = new StreamWriter(Path.Combine(logDir, "console-error.log"), false,
                                          new UTF8Encoding(false));
            consoleErr.AutoFlush = true;

            serverProc = new Process();
            serverProc.StartInfo = CreateServerStartInfo();
            WireServerConsole();
            if (!serverProc.Start())
            {
                throw new IOException("无法启动本地服务端。");
            }

            startedServerByMe = true;
            serverProc.BeginOutputReadLine();
            serverProc.BeginErrorReadLine();

            return WaitForLocalServer();
        }

        private ProcessStartInfo CreateServerStartInfo()
        {
            ProcessStartInfo psi = new ProcessStartInfo();
            psi.FileName = javaExe;
            bool ecoServer = P9Adapter.Eco(flags.Profile);
            bool hasWaterNav = File.Exists(Path.Combine(serverDirectory, @"data\water_zones_nav.json"));
            string navFlags =
                (hasWaterNav && flags.Profile != "potato-512mb-720p-30fps")
                    ? "-Djfzr.p9.physics=true -Djfzr.p9.waterNav=data/water_zones_nav.json "
                    : "";
            string heap = ResolveServerHeap(ecoServer);
            psi.Arguments = heap + navFlags +
                            "-Dfile.encoding=UTF-8 --enable-native-access=ALL-UNNAMED " +
                            "-Djfzr.config=config.properties -Djfzr.log.dir=server-source/logs " +
                            "-Djfzr.control.file=server-source/run/control.json " +
                            "-cp \"server-source/build/server.jar;app/lib/*\" org.jfzr.Bootstrap";
            psi.WorkingDirectory = serverDirectory;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            psi.StandardOutputEncoding = Encoding.UTF8;
            psi.StandardErrorEncoding = Encoding.UTF8;

            return psi;
        }

        private static string ResolveServerHeap(bool ecoServer)
        {
            // ZGC on Windows requires Windows 10 1803 (Build 17134+); Win7 SP1 / Win8 / Win8.1 /
            // early Win10 use low-pause G1GC.
            string heap;
            if (ecoServer)
            {
                heap = "-Xms24m -Xmx160m -XX:+UseSerialGC -XX:TieredStopAtLevel=1 " +
                       "-XX:ActiveProcessorCount=2 " +
                       "-XX:MinHeapFreeRatio=5 -XX:MaxHeapFreeRatio=20 -XX:-ShrinkHeapInSteps " +
                       "-XX:PerfDataSamplingInterval=5000 -XX:ReservedCodeCacheSize=48m " +
                       "-Djfzr.p9.eco=true -Djfzr.p9.aoi=true " +
                       "-Dio.netty.allocator.numHeapArenas=1 -Dio.netty.allocator.numDirectArenas=1 ";
            }
            else if (NativeMethods.SupportsZgcOnWindows())
            {
                heap = "-XX:+UseZGC -Xms48m -Xmx512m -XX:ZUncommitDelay=30 " +
                       "-XX:ActiveProcessorCount=4 " + "-Dio.netty.allocator.numHeapArenas=2 " +
                       "-Dio.netty.allocator.numDirectArenas=2 -Djfzr.p9.aoi=true ";
            }
            else
            {
                heap = "-XX:+UseG1GC -XX:MaxGCPauseMillis=10 -Xms48m -Xmx384m " +
                       "-XX:ActiveProcessorCount=4 " +
                       "-XX:MinHeapFreeRatio=10 -XX:MaxHeapFreeRatio=30 " +
                       "-Dio.netty.allocator.numHeapArenas=2 " +
                       "-Dio.netty.allocator.numDirectArenas=2 -Djfzr.p9.aoi=true ";
            }
            return heap;
        }

        private void WireServerConsole()
        {
            object outLock = new object();
            object errLock = new object();
            serverProc.OutputDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
            {
                WriteServerOutput(consoleOut, outLock, eventArgs.Data);
            };
            serverProc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs eventArgs)
            {
                WriteServerOutput(consoleErr, errLock, eventArgs.Data);
            };
        }

        private static void WriteServerOutput(StreamWriter writer, object gate, string line)
        {
            if (line == null)
            {
                return;
            }
            lock (gate)
            {
                try
                {
                    writer.WriteLine(line);
                }
                catch
                {
                    FallbackJournal.Observe(FallbackKind.Output);
                }
            }
        }

        private int WaitForLocalServer()
        {
            DateTime deadline = DateTime.UtcNow.AddSeconds(90);
            bool ready = false;
            int lastTick = -1;
            while (DateTime.UtcNow < deadline)
            {
                Application.DoEvents();
                if (serverProc.HasExited)
                {
                    CloseSplash(splash);
                    ShowError("本地服务端启动意外退出（退出码 " + serverProc.ExitCode +
                              "）。\r\n请查看日志：" + Path.Combine(logDir, "console-error.log"));
                    return 3;
                }
                if (IsServerReady("127.0.0.1", serverPorts))
                {
                    ready = true;
                    break;
                }
                int seconds = (int)(trace.Milliseconds / 1000);
                if (seconds != lastTick)
                {
                    lastTick = seconds;
                    trace.Status(splash, "等待本机服务端端口");
                }
                Thread.Sleep(200);
            }

            if (!ready)
            {
                CloseSplash(splash);
                ShowError("本地服务端在 90 秒内未完成端口 " +
                          string.Format("{0}/{1}/{2}", serverPorts[0], serverPorts[1], serverPorts[2]) +
                          " 就绪。\r\n请查看日志：" + Path.Combine(logDir, "server.log"));
                return 4;
            }
            return 0;
        }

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

    private static bool VisibleClientWindow(Process process)
    {
        try
        {
            process.Refresh();
            IntPtr handle = process.MainWindowHandle;
            return handle != IntPtr.Zero && NativeMethods.IsWindowVisible(handle);
        }
        catch (InvalidOperationException)
        {
            return false;
        }
        catch (System.ComponentModel.Win32Exception)
        {
            return false;
        }
    }

    private static int DesktopRefreshRate()
    {
        try
        {
            NativeMethods.DEVMODE mode = new NativeMethods.DEVMODE();
            mode.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            return NativeMethods.EnumDisplaySettings(null, -1, ref mode) && mode.dmDisplayFrequency > 1
                       ? mode.dmDisplayFrequency
                       : 0;
        }
        catch
        {
            return 0;
        }
    }

    private static NotifyIcon CreateTray(string root)
    {
        NotifyIcon tray = new NotifyIcon();
        tray.Text = "疾风之刃本地启动器：下次启动档位";
        tray.Icon = SystemIcons.Application;
        tray.ContextMenuStrip = new ContextMenuStrip();
        tray.ContextMenuStrip.Items.Add("下次启动：保留原设置", null,
                                        delegate
                                        {
                                            SaveTrayChoice(root, LaunchOptions.Existing, tray);
                                        });
        foreach (string name in LaunchOptions.Names)
        {
            if (LaunchOptions.IsP6Profile(name))
            {
                continue;
            }

            AddTrayChoice(tray.ContextMenuStrip.Items, root, tray, name, "下次启动：" + name);
        }
        AddTrayChoice(tray.ContextMenuStrip.Items, root, tray, "auto", "下次启动：自动识别显卡和供电");
        ToolStripMenuItem p6Menu = new ToolStripMenuItem("P6 档位（下次启动生效）");
        tray.ContextMenuStrip.Items.Add(p6Menu);
        foreach (string name in LaunchOptions.P6Profiles())
        {
            AddTrayChoice(p6Menu.DropDownItems, root, tray, name, name);
        }

        tray.ContextMenuStrip.Items.Add("联机/远程服务器地址（XP/32位或局域网）...", null, delegate {
            try
            {
                string srvFile = Path.Combine(root, "launcher-server.txt");
                string cur = File.Exists(srvFile) ? File.ReadAllText(srvFile).Trim() : "";
                string next = PromptRemoteServerHost(cur, false);
                if (next == null)
                {
                    return;
                }

                LaunchOptions.SaveServerHost(root, next);
                tray.ShowBalloonTip(2500, "服务器地址已保存（下次启动生效）",
                                    LaunchOptions.IsLocalHost(next) ? "本机离线单机模式 (127.0.0.1)" : next,
                                    ToolTipIcon.Info);
            }
            catch (Exception error)
            {
                tray.ShowBalloonTip(2500, "保存服务器地址失败", error.Message, ToolTipIcon.Warning);
            }
        });
        tray.ContextMenuStrip.Items.Add("诊断：本机回退计数（不含路径）", null, delegate {
            MessageBox.Show(LocalFallbackDiagnostics.Summary(), "本机回退计数",
                            MessageBoxButtons.OK, MessageBoxIcon.Information);
        });
        tray.ContextMenuStrip.Items.Add("诊断：本机日志与转储位置", null, delegate {
            try
            {
                Process.Start("explorer.exe", "\"" + root + "\"");
            }
            catch
            {
                LocalFallbackDiagnostics.openLogFolder();
            }
        });
        tray.Visible = true;
        return tray;
    }

    private static void AddTrayChoice(ToolStripItemCollection items, string root, NotifyIcon tray,
                                      string profile, string label)
    {
        items.Add(label, null, delegate
        {
            SaveTrayChoice(root, profile, tray);
        });
    }

    private static void SaveTrayChoice(string root, string choice, NotifyIcon tray)
    {
        try
        {
            LaunchOptions.SaveChoice(root, choice);
            tray.ShowBalloonTip(2000, "下次启动生效", choice, ToolTipIcon.Info);
        }
        catch (IOException)
        {
            tray.ShowBalloonTip(2000, "未能保存档位", "请检查本地文件。", ToolTipIcon.Warning);
        }
        catch (UnauthorizedAccessException)
        {
            tray.ShowBalloonTip(2000, "未能保存档位", "请检查目录权限。", ToolTipIcon.Warning);
        }
    }

    private static void RecordCrashHint(string root, int code)
    {
        try
        {
            string log = Path.Combine(root, "launcher-p4-last-crash.txt");
            // Do not move dumps (they may contain sensitive in-memory data).
            File.WriteAllText(log,
                              DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture) +
                                  " ExitCode=" + code +
                                  ("\r\n检查本机 Client.p4-session.log、客户端目录及 Windows " +
                                   "错误报告/LocalDumps；转储不要上传。\r\n"),
                              new UTF8Encoding(false));
        }
        catch (IOException)
        {
            LocalFallbackDiagnostics.crashHintIo();
        }
        catch (UnauthorizedAccessException)
        {
            LocalFallbackDiagnostics.crashHintPermission();
        }
    }

    private static int RunSelfTest(string baseDir, string outPath)
    {
        string gameExe = Path.Combine(baseDir, "JFZR.exe");
        string configXml = Path.Combine(baseDir, "systemconfig.xml");
        string optionXml = Path.Combine(baseDir, "option.xml");
        string splashPng = Path.Combine(baseDir, "KritikaSplash.png");
        string iconIco = Path.Combine(baseDir, "Kritika.ico");
        string serDir = Path.Combine(baseDir, "ser");
        string javaExe = Path.Combine(serDir, @"runtime\bin\java.exe");
        string serverJar = Path.Combine(serDir, @"server-source\build\server.jar");
        string controlJson = Path.Combine(serDir, @"server-source\run\control.json");

        int[] serverPorts = ReadServerPorts(baseDir);
        bool filesOk =
            File.Exists(gameExe) && File.Exists(configXml) && File.Exists(javaExe) && File.Exists(serverJar);
        bool portsReady = IsServerReady(serverPorts);
        bool pingOk = SendControlVerb(controlJson, "PING");
        string optionStatus = CheckOptionXmlReadOnly(optionXml);
        bool gameRunning;
        using (Process existing = FindRunningGame(gameExe))
        {
            gameRunning = existing != null;
        }

        string report =
            string.Format("{{\r\n" + "  \"self_test\": true,\r\n" + "  \"files_ok\": {0},\r\n" +
                              "  \"splash_exists\": {1},\r\n" + "  \"icon_exists\": {2},\r\n" +
                              "  \"configured_ports\": [{7}, {8}, {9}],\r\n" + "  \"ports_ready\": {3},\r\n" +
                              "  \"control_ping_ok\": {4},\r\n" + "  \"option_xml\": \"{5}\",\r\n" +
                              "  \"game_currently_running\": {6}\r\n" + "}}",
                          filesOk ? "true" : "false",
                          File.Exists(splashPng) ? "true" : "false",
                          File.Exists(iconIco) ? "true" : "false",
                          portsReady ? "true" : "false",
                          pingOk ? "true" : "false",
                          Regex.Replace(optionStatus, "[^a-zA-Z0-9_(), :.=+-]", ""),
                          gameRunning ? "true" : "false",
                          serverPorts[0], serverPorts[1], serverPorts[2]);

        if (!string.IsNullOrEmpty(outPath))
        {
            File.WriteAllText(outPath, report, Encoding.UTF8);
        }
        return filesOk ? 0 : 1;
    }

    private static string CheckOptionXmlReadOnly(string path)
    {
        if (!File.Exists(path))
        {
            return "missing";
        }

        try
        {
            using (FileStream fs = File.OpenRead(path))
            {
                if (fs.ReadByte() != 0xFF || fs.ReadByte() != 0xFE)
                {
                    return "non_utf16le_bom";
                }
            }

            XmlDocument doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
            XmlNode opt = doc.SelectSingleNode("/allm/Option");
            if (opt == null)
            {
                return "missing_option_node";
            }

            XmlElement res = opt.SelectSingleNode("Resolution") as XmlElement;
            XmlElement mode = opt.SelectSingleNode("ScreenMode") as XmlElement;
            if (res == null || mode == null)
            {
                return "missing_display_nodes";
            }

            return "valid:" + res.GetAttribute("value") + ":mode=" + mode.GetAttribute("value");
        }
        catch
        {
            return "invalid_xml";
        }
    }

    private static void GetLogicalScreenMetrics(out int logicalBoundsW, out int logicalBoundsH,
                                                out int logicalWorkW, out int logicalWorkH)
    {
        Rectangle bounds = Screen.PrimaryScreen.Bounds;
        Rectangle work = Screen.PrimaryScreen.WorkingArea;
        float dpiX = 96.0f;
        float dpiY = 96.0f;
        try
        {
            using (Graphics graphics = Graphics.FromHwnd(IntPtr.Zero))
            {
                if (graphics.DpiX > 0.0f)
                {
                    dpiX = graphics.DpiX;
                }

                if (graphics.DpiY > 0.0f)
                {
                    dpiY = graphics.DpiY;
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.dpiRead();
        }
        // JFZR.exe is DPI-unaware, so its windowed Resolution must be expressed in 96-DPI logical pixels
        // to avoid overflowing the monitor when Windows desktop scaling (>100%) is active.
        logicalBoundsW = Math.Max(640, (int)Math.Round(bounds.Width * 96.0 / dpiX));
        logicalBoundsH = Math.Max(480, (int)Math.Round(bounds.Height * 96.0 / dpiY));
        logicalWorkW = Math.Max(640, (int)Math.Round(work.Width * 96.0 / dpiX));
        logicalWorkH = Math.Max(480, (int)Math.Round(work.Height * 96.0 / dpiY));
    }

    private static void PickStandardSafeResolution(int logicalWorkW, int logicalWorkH, out int safeW,
                                                   out int safeH)
    {
        // Pick the largest hardware-enumerated 32-bit display mode that fits inside the logical working
        // area (e.g. 1920x1080 on a 2560x1440@125% desktop) so JFZR.exe's D3D9 screenmode validator never
        // rejects it.
        int bestW = 0;
        int bestH = 0;
        try
        {
            NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
            dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
            {
                if (dm.dmBitsPerPel == 32 && dm.dmPelsWidth >= 640 && dm.dmPelsHeight >= 480 &&
                    dm.dmPelsWidth <= logicalWorkW && dm.dmPelsHeight <= logicalWorkH)
                {
                    long area = (long)dm.dmPelsWidth * (long)dm.dmPelsHeight;
                    long bestArea = (long)bestW * (long)bestH;
                    if (area > bestArea)
                    {
                        bestW = dm.dmPelsWidth;
                        bestH = dm.dmPelsHeight;
                    }
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.displayList();
        }

        if (bestW >= 640 && bestH >= 480)
        {
            safeW = bestW;
            safeH = bestH;
            return;
        }
        // Do not fabricate a driver mode when enumeration is unavailable.
        throw new InvalidOperationException("找不到能显示在桌面内的 32 位 D3D9 分辨率。");
    }

    private static bool IsEnumeratedDisplayMode(int modeWidth, int modeHeight)
    {
        try
        {
            NativeMethods.DEVMODE dm = new NativeMethods.DEVMODE();
            dm.dmSize = (short)Marshal.SizeOf(typeof(NativeMethods.DEVMODE));
            for (int modeIdx = 0; NativeMethods.EnumDisplaySettings(null, modeIdx, ref dm); modeIdx++)
            {
                if (dm.dmBitsPerPel == 32 && dm.dmPelsWidth == modeWidth && dm.dmPelsHeight == modeHeight)
                {
                    return true;
                }
            }
        }
        catch
        {
            LocalFallbackDiagnostics.displayCheck();
        }
        return false;
    }

    private static XmlElement OptionTree(XmlDocument doc)
    {
        if (doc.DocumentElement == null || doc.DocumentElement.Name != "allm")
        {
            throw new FormatException("option.xml 根节点不正确。");
        }

        XmlElement options = ProfileSettings.Child(doc.DocumentElement, "Option", false);
        if (options == null)
        {
            throw new FormatException("option.xml 缺少唯一 Option 节点。");
        }

        return options;
    }

    private static void EnsureSafeOptionXml(string path, ProfileSettings profile, LaunchOptions flags,
                                            int? matchedFps)
    {
        int boundW, boundH, workW, workH;
        GetLogicalScreenMetrics(out boundW, out boundH, out workW, out workH);
        bool forceWrite;
        XmlDocument doc = LoadOrRecoverOptionXml(path, out forceWrite);
        XmlElement opt = OptionTree(doc);
        forceWrite |= RepairOptionResolution(opt, flags, boundW, boundH, workW, workH);
        forceWrite |= profile.ApplyOption(opt, flags, matchedFps);
        if (forceWrite)
        {
            WriteUtf16LeXml(path, doc);
        }
    }

    private static XmlDocument LoadOrRecoverOptionXml(string path, out bool forceWrite)
    {
        XmlDocument doc = null;
        forceWrite = false;
        if (File.Exists(path))
        {
            try
            {
                doc = ProfileSettings.ReadXml(path, 32L * 1024 * 1024);
                OptionTree(doc);
                using (FileStream stream = File.OpenRead(path))
                {
                    forceWrite = stream.ReadByte() != 0xFF || stream.ReadByte() != 0xFE;
                }
            }
            catch (XmlException)
            {
                doc = null;
            }
            catch (FormatException)
            {
                doc = null;
            }
            if (doc == null)
            {
                string backup = Path.Combine(Path.GetDirectoryName(path), "option.sm1.bak");
                if (!File.Exists(backup))
                {
                    throw new IOException("原 option.xml 损坏，没有可解析备份；原文件未改。");
                }

                doc = ProfileSettings.ReadXml(backup, 32L * 1024 * 1024);
                OptionTree(doc);
                string saved = path + ".invalid-" + Guid.NewGuid().ToString("N") + ".bak";
                File.Copy(path, saved, false);
                forceWrite = true;
            }
        }
        else
        {
            doc = new XmlDocument();
            doc.XmlResolver = null;
            doc.LoadXml("<allm version=\"(0,0)\"><Option type=\"Option\" version=\"(1,0)\" /></allm>");
            forceWrite = true;
        }

        return doc;
    }

    private static bool RepairOptionResolution(XmlElement opt, LaunchOptions flags, int boundW, int boundH,
        int workW, int workH)
    {
        bool forceWrite = false;
        XmlElement res = ProfileSettings.Child(opt, "Resolution", false);
        XmlElement mode = ProfileSettings.Child(opt, "ScreenMode", false);
        bool validMode = mode != null && mode.GetAttribute("type") == "uint32" &&
                         Array.IndexOf(new string[] { "0", "1", "2" }, mode.GetAttribute("value")) >= 0;
        int oldWidth, oldHeight;
        Match dimensions =
            Regex.Match(res == null ? "" : res.GetAttribute("value"), @"^\(\s*(\d+)\s*,\s*(\d+)\s*\)$");
        int maxW = validMode && mode.GetAttribute("value") != "0" ? boundW : workW;
        int maxH = validMode && mode.GetAttribute("value") != "0" ? boundH : workH;
        bool validRes = res != null && res.GetAttribute("type") == "int2" && dimensions.Success &&
                        int.TryParse(dimensions.Groups[1].Value, out oldWidth) &&
                        int.TryParse(dimensions.Groups[2].Value, out oldHeight) && oldWidth >= 640 &&
                        oldHeight >= 480 && oldWidth <= maxW && oldHeight <= maxH &&
                        IsEnumeratedDisplayMode(oldWidth, oldHeight);
        if (flags.Profile == "ultrabook-intel-cool-45fps" || flags.Profile == "ultrabook-igpu-cool-45fps" ||
            flags.Profile == "potato-512mb-720p-30fps")
        {
            int[,] sizes = { { 1280, 720 }, { 1366, 768 }, { 1280, 768 } };
            for (int candidateIndex = 0; candidateIndex < sizes.GetLength(0); ++candidateIndex)
            {
                int candidateWidth = sizes[candidateIndex, 0], candidateHeight = sizes[candidateIndex, 1];
                if (candidateWidth > maxW || candidateHeight > maxH ||
                    !IsEnumeratedDisplayMode(candidateWidth, candidateHeight))
                {
                    continue;
                }

                forceWrite |= ProfileSettings.SetOption(
                    opt, "Resolution", "int2", string.Format("({0}, {1} )", candidateWidth, candidateHeight));
                validRes = true;
                break;
            }
        }
        if (!validRes)
        {
            int safeW, safeH;
            PickStandardSafeResolution(workW, workH, out safeW, out safeH);
            forceWrite |= ProfileSettings.SetOption(opt, "Resolution", "int2",
                                                    string.Format("({0}, {1} )", safeW, safeH));
        }
        if (!validRes || !validMode)
        {
            forceWrite |= ProfileSettings.SetOption(opt, "ScreenMode", "uint32", "0");
        }

        return forceWrite;
    }

    private static void WriteUtf16LeXml(string path, XmlDocument doc)
    {
        string tmp =
            Path.Combine(Path.GetDirectoryName(path), ".option-" + Guid.NewGuid().ToString("N") + ".tmp");
        XmlWriterSettings settings = new XmlWriterSettings();
        settings.Encoding = new UnicodeEncoding(false, true);
        settings.Indent = false;
        settings.NewLineHandling = NewLineHandling.None;
        settings.OmitXmlDeclaration = !(doc.FirstChild is XmlDeclaration);
        try
        {
            using (XmlWriter xw = XmlWriter.Create(tmp, settings))
            {
                doc.Save(xw);
            }
            NativeMethods.SafeReplaceFile(tmp, path);
        }
        finally
        {
            TryDeleteOptionTempFile(tmp);
        }
    }

    private static void TryDeleteOptionTempFile(string path)
    {
        if (!File.Exists(path))
        {
            return;
        }
        try
        {
            File.Delete(path);
        }
        catch
        {
            FallbackJournal.Observe(FallbackKind.Closing);
        }
    }

    private static bool IsPortListening(string host, int port)
    {
        try
        {
            using (TcpClient tcp = new TcpClient())
            {
                IAsyncResult ar = tcp.BeginConnect(host, port, null, null);
                using (WaitHandle wait = ar.AsyncWaitHandle)
                {
                    if (!wait.WaitOne(500, false))
                    {
                        return false;
                    }
                }

                tcp.EndConnect(ar);
                return tcp.Connected;
            }
        }
        catch
        {
            return false;
        }
    }

    private static bool IsServerReady(string host, int[] ports)
    {
        for (int portIndex = 0; portIndex < ports.Length; portIndex++)
        {
            if (!IsPortListening(host, ports[portIndex]))
            {
                return false;
            }
        }
        return true;
    }

    private static bool IsServerReady(int[] ports)
    {
        return IsServerReady("127.0.0.1", ports);
    }

    private static bool SendControlVerb(string controlJsonPath, string verb, int? ownPid = null)
    {
        if (!File.Exists(controlJsonPath))
        {
            return false;
        }

        try
        {
            string json = File.ReadAllText(controlJsonPath, Encoding.UTF8);
            Match pm = Regex.Match(json, "\"port\"\\s*:\\s*(\\d+)");
            Match tm = Regex.Match(json, "\"token\"\\s*:\\s*\"([^\"]+)\"");
            Match idm = Regex.Match(json, "\"pid\"\\s*:\\s*(\\d+)");
            if (!pm.Success || !tm.Success || !idm.Success)
            {
                return false;
            }

            int port;
            int pidNumber;
            if (!int.TryParse(pm.Groups[1].Value, out port) || port < 1 || port > 65535 ||
                !int.TryParse(idm.Groups[1].Value, out pidNumber) ||
                (ownPid.HasValue && ownPid.Value != pidNumber))
            {
                return false;
            }

            string token = tm.Groups[1].Value;
            string pid = idm.Groups[1].Value;

            using (TcpClient tcp = new TcpClient())
            {
                IAsyncResult ar = tcp.BeginConnect("127.0.0.1", port, null, null);
                using (WaitHandle wait = ar.AsyncWaitHandle)
                {
                    if (!wait.WaitOne(1500, false))
                    {
                        return false;
                    }
                }

                tcp.EndConnect(ar);
                using (NetworkStream ns = tcp.GetStream())
                {
                    ns.ReadTimeout = 2000;
                    byte[] payload = Encoding.ASCII.GetBytes(verb + " " + token + "\n");
                    ns.Write(payload, 0, payload.Length);
                    using (StreamReader reader = new StreamReader(ns, Encoding.ASCII))
                    {
                        string line = reader.ReadLine();
                        return string.Equals(line, "OK " + pid, StringComparison.Ordinal);
                    }
                }
            }
        }
        catch
        {
            return false;
        }
    }

    private static void TryGracefulStopServer(string controlJsonPath, Process serverProc)
    {
        if (serverProc == null)
        {
            return;
        }

        try
        {
            if (!serverProc.HasExited && SendControlVerb(controlJsonPath, "STOP", serverProc.Id))
            {
                serverProc.WaitForExit(15000);
            }
        }
        catch (InvalidOperationException)
        {
            FallbackJournal.Observe(FallbackKind.Closing);
        }
        // Never force-kill a database-owning server merely because it did not acknowledge STOP.
    }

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
