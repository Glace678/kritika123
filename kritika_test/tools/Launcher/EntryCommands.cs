// 【职责】分派已解析的启动器命令，区分设置、报表、预检与桌面启动。
// 【上下游】Program.RunEntry 做统一边界检查后调用；实际设置窗和工具不变。
// 【不变量】设置、诊断、健康报告都不能顺带执行游戏启动。
// 【修改指引】使用 --settings 和已有无游戏实机回归核对入口；不为测试启动第三方客户端。
using System;
using System.IO;
using System.Windows.Forms;

namespace KritikaOfflineLauncher
{
internal static partial class Program
{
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

    private static int DispatchCommand(string baseDir, string[] args)
    {
        if (args.Length == 3 && args[0] == "--p9-frame-report")
        {
            return ThermalMonitor.FrameReport(args[1], args[2]);
        }

        if (args.Length == 1 && args[0] == "--settings")
        {
            L153ManifestGate.VerifyProfilesBeforeSettings(baseDir);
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

        L153ManifestGate.VerifyBeforeLaunch(baseDir, flags);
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
