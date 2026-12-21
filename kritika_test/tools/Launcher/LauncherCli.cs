// 【模块职责】启动参数、选项约束和本地偏好。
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
}
