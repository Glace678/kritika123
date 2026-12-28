// 【模块职责】原生窗口、显示与操作系统能力。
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
internal static partial class NativeMethods
{
    public const int SW_SHOW = 5;
    public const int SW_RESTORE = 9;
    public static readonly IntPtr HWND_TOPMOST = new IntPtr(-1);
    public static readonly IntPtr HWND_NOTOPMOST = new IntPtr(-2);
    public const uint SWP_NOSIZE = 0x0001;
    public const uint SWP_NOMOVE = 0x0002;
    public const uint SWP_SHOWWINDOW = 0x0040;

    public delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [StructLayout(LayoutKind.Sequential)]
    public struct RECT
    {
        public int Left, Top, Right, Bottom;
    }

    [DllImport("user32.dll")]
    public static extern bool EnumWindows(EnumWindowsProc lpEnumFunc, IntPtr lParam);

    [DllImport("user32.dll")]
    public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);

    [DllImport("user32.dll")]
    public static extern bool SetWindowPos(IntPtr hWnd, IntPtr hWndInsertAfter, int X, int Y,
                                           int cx, int cy, uint uFlags);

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

    internal static bool IsProcessForeground(int processId)
    {
        if (processId <= 0)
        {
            return false;
        }
        IntPtr hwnd = GetForegroundWindow();
        if (hwnd == IntPtr.Zero)
        {
            return false;
        }
        uint owner;
        GetWindowThreadProcessId(hwnd, out owner);
        return owner == (uint)processId;
    }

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
}
}
