// 【模块职责】收集性能诊断与预热路径。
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

        return WriteNewDiagnostic(flags.PerfDiagnoseOut, json, invalidP9.Count == 0 ? 0 : 9);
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
        string path = Path.Combine(root, "p9_warmup_paths.txt");
        if (!File.Exists(path))
        {
            return 0;
        }
        int warmupCount = 0;
        try
        {
            foreach (string line in File.ReadLines(path))
            {
                if (!string.IsNullOrWhiteSpace(line))
                {
                    warmupCount++;
                }
            }
        }
        catch (IOException)
        {
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        catch (UnauthorizedAccessException)
        {
            FallbackJournal.Observe(FallbackKind.Capability);
        }
        return warmupCount;
    }
}
}
