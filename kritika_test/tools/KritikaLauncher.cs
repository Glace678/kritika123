// 【模块职责】选择命令行模式和主线程入口。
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
internal static partial class Program
{
    private static readonly int[] DefaultServerPorts = new int[] { 23331, 23332, 23333 };

    // Removing the last separator from a drive root would turn D:\ into drive-relative D:.
    internal static string InstallDirectory(string path)
    {
        string fullPath = Path.GetFullPath(path);
        string drive = Path.GetPathRoot(fullPath);
        if (fullPath.Length <= drive.Length)
        {
            return drive;
        }
        return fullPath.TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
    }

    private static int RunHealthOnly(string baseDir, LaunchOptions flags)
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

    [STAThread]
    private static int Main(string[] args)
    {
        string baseDir = InstallDirectory(AppDomain.CurrentDomain.BaseDirectory);
        L153AtomicTransaction.RecoverPendingBackups(baseDir);
        return RunEntry(baseDir, args, Console.Error);
    }

    internal static int RunEntry(string baseDir, string[] args, TextWriter errorOut)
    {
        string[] safeArgs;
        string faultCode;
        if (!L153PathGuard.TryGuardCliArgs(baseDir, args, out safeArgs, out faultCode))
        {
            if (errorOut != null)
            {
                errorOut.WriteLine(faultCode);
            }
            return 9;
        }

        try
        {
            L153ProcessBoundaryGuard.VerifyBeforeLaunch(baseDir, safeArgs);
            return DispatchCommand(baseDir, safeArgs);
        }
        catch (L153BoundaryViolationException boundaryError)
        {
            Console.Error.WriteLine(boundaryError.Message);
            ShowError("启动器进程边界校验未通过：\r\n" + boundaryError.Message);
            return 9;
        }
        catch (Exception error)
        {
            ShowError("启动器设置或参数无效：\r\n" + error.Message);
            return 9;
        }
    }

    private static int DispatchCommand(string baseDir, string[] args)
    {
        if (args.Length == 3 && args[0] == "--p9-frame-report")
        {
            return ThermalMonitor.FrameReport(args[1], args[2]);
        }

        if (args.Length == 1 && args[0] == "--settings")
        {
            Application.EnableVisualStyles();
            OpenPlayerSettings(baseDir);
            return 0;
        }

        LaunchOptions flags = LaunchOptions.Parse(args, baseDir);
        if (flags.P6Health)
        {
            return RunHealthOnly(baseDir, flags);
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
}
}
