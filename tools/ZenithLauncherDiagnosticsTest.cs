// 【模块职责】只执行命令行解析及合成异常计数断言。
// 【上游入口与下游输出】使用空测试目录，输出固定断言计数。
// 【线程模型与不变量】不调启动器主方法、不创建 GUI；两个合成线程只增加固定字段。
// 【安全修改指南】不加真实配置、异常正文、网络和进程恢复操作。
using System;
using System.IO;
using System.Threading;
using KritikaOfflineLauncher;
internal static class ZenithLauncherDiagnosticsTest
{
    private static void Check(bool pass)
    {
        if (!pass)
        {
            throw new InvalidOperationException("pure fixture assertion");
        }
    }
    private static void ManyIcons()
    {
        for (int index = 0; index < 2000; ++index)
        {
            LocalFallbackDiagnostics.iconLoad();
        }
    }

    private static void Main(string[] args)
    {
        Check(args.Length == 1 && LaunchOptions.Names.Length == 19);
        foreach (string name in LaunchOptions.Names)
        {
            var parsed = LaunchOptions.Parse(new[] { "--profile", name, "--foreground-fps", "50" }, args[0]);
            Check(parsed.Profile == name && parsed.Fps == "50" && !parsed.Diagnostic);
        }
        bool rejected = false;
        try
        {
            LaunchOptions.Parse(new[] { "--profile", "synthetic-unknown" }, args[0]);
        }
        catch (ArgumentException)
        {
            rejected = true;
        }
        Check(rejected);
        string baseline = LocalFallbackDiagnostics.Summary();
        Check(baseline.Contains("图标载入：0") && baseline.Contains("窗口 DPI 取值：0"));
        Thread concurrent = new Thread(ManyIcons);
        concurrent.Start();
        ManyIcons();
        concurrent.Join();
        try
        {
            throw new IOException("synthetic-sensitive-not-for-snapshot");
        }
        catch (IOException)
        {
            LocalFallbackDiagnostics.dpiRead();
        }
        string snapshot = LocalFallbackDiagnostics.Summary();
        Check(snapshot.Contains("图标载入：4000") && snapshot.Contains("窗口 DPI 取值：1"));
        Check(snapshot.Split(new[] { "\r\n" }, StringSplitOptions.None).Length == 9);
        Check(!snapshot.Contains("synthetic-sensitive-not-for-snapshot"));
        Console.WriteLine("19 profile parses; 1 rejection; 4 counter/privacy assertions");
    }
}
