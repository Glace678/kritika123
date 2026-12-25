// 【模块职责】测试解析、异常计数和临时目录中缺源替换失败的原文件恢复。
// 【上游入口与下游输出】仅在新空测试目录创建临时文件，不调用正式启动入口。
// 【线程模型与不变量】不调启动器主方法、不创建 GUI；两个合成线程只增加固定字段。
// 【安全修改指南】不加真实配置、异常正文、网络和进程恢复操作。
using System;
using System.Collections.Generic;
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

    private static void ConcurrentReadMisses()
    {
        for (int index = 0; index < 2000; ++index)
        {
            FallbackJournal.Observe(FallbackKind.FileRead);
        }
    }

    private static void MissingSourcePreservesOriginal(string root)
    {
        Check(Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length == 0);
        string ordinary = Path.Combine(root, "sensitive-synthetic-target.ini");
        string missing = Path.Combine(root, "absent-source.ini");
        byte[] original = new byte[] { 112, 52, 51, 13, 10 };
        using (var output = new FileStream(ordinary, FileMode.CreateNew, FileAccess.Write))
        {
            output.Write(original, 0, original.Length);
        }
        bool failed = false;
        try
        {
            NativeMethods.SafeReplaceFile(missing, ordinary);
        }
        catch (IOException)
        {
            failed = true;
        }
        Check(failed && !File.Exists(missing));
        Check(Directory.GetFileSystemEntries(root).Length == 1);
        Check(Convert.ToBase64String(File.ReadAllBytes(ordinary)) == Convert.ToBase64String(original));
        string report = LocalFallbackDiagnostics.Summary();
        Check(!report.Contains("配置写入回退") && !report.Contains("备份保留或未能恢复"));
        Check(!report.Contains("sensitive-synthetic-target") && !report.Contains("absent-source"));
        byte[] replacement = new byte[] { 54, 50, 13, 10 };
        File.WriteAllBytes(missing, replacement);
        NativeMethods.SafeReplaceFile(missing, ordinary);
        Check(Convert.ToBase64String(File.ReadAllBytes(ordinary)) == Convert.ToBase64String(replacement));
        Check(!File.Exists(missing) && Directory.GetFileSystemEntries(root).Length == 1);
        File.Delete(ordinary);
    }

    private static void VerifyCounts()
    {
        Thread worker = new Thread(ConcurrentReadMisses);
        worker.Start();
        ConcurrentReadMisses();
        worker.Join();
        string active = FallbackJournal.ActiveRows();
        Check(active.Contains("预热文件读取：4000") && !active.Contains("配置写入回退"));
        Check(active.Split(new[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries).Length == 1);
        for (int index = 0; index < (int)FallbackKind.Count; ++index)
        {
            FallbackJournal.Observe((FallbackKind)index);
        }
        string full = FallbackJournal.ActiveRows();
        Check(full.Contains("预热文件读取：4001") && full.Contains("配置写入回退：1"));
        Check(full.Contains("备份保留或未能恢复：1"));
        string[] rows = full.Split(new[] { "\r\n" }, StringSplitOptions.RemoveEmptyEntries);
        Check(rows.Length == (int)FallbackKind.Count);
    }

    private static void MergeSettings(string root)
    {
        Check(Directory.Exists(root) && Directory.GetFileSystemEntries(root).Length == 0);
        var initial = PlayerVideoChoices.Read(root);
        var foreground = new Dictionary<string, string>(initial);
        var background = new Dictionary<string, string>(initial);
        foreground["ForegroundMaxFrameRate"] = "120";
        background["BackgroundMaxFrameRate"] = "20";
        PlayerVideoChoices.SaveChanges(root, initial, foreground);
        PlayerVideoChoices.SaveChanges(root, initial, background);
        var merged = PlayerVideoChoices.Read(root);
        Check(merged.Count == 2 && merged["ForegroundMaxFrameRate"] == "120");
        Check(merged["BackgroundMaxFrameRate"] == "20");
        var conflict = new Dictionary<string, string>(initial);
        conflict["ForegroundMaxFrameRate"] = "60";
        bool refused = false;
        try
        {
            PlayerVideoChoices.SaveChanges(root, initial, conflict);
        }
        catch (IOException error)
        {
            refused = error.Message.Contains("另一窗口");
        }
        Check(refused && PlayerVideoChoices.Read(root)["ForegroundMaxFrameRate"] == "120");
        PlayerVideoChoices.SaveChanges(root, initial, foreground); // Same edit is idempotent.
        var inherited = new Dictionary<string, string>(merged);
        inherited.Remove("BackgroundMaxFrameRate");
        PlayerVideoChoices.SaveChanges(root, merged, inherited);
        Check(!PlayerVideoChoices.Read(root).ContainsKey("BackgroundMaxFrameRate"));
        PlayerVideoChoices.SaveChanges(root, merged, merged); // A stale unedited window must not restore it.
        Check(PlayerVideoChoices.Read(root).Count == 1);
        Check(Directory.GetFileSystemEntries(root).Length == 1);
        Console.WriteLine("PASS independent settings, same-field conflict, inherited value and stale no-op");
    }

    private static void Main(string[] args)
    {
        if (args.Length == 2 && args[0] == "--install-root")
        {
            string drive = Path.GetPathRoot(Path.GetFullPath(args[1]));
            string target = Path.Combine(Program.InstallDirectory(drive), "settings.xml");
            Check(String.Equals(target, Path.Combine(drive, "settings.xml"), StringComparison.OrdinalIgnoreCase));
            Check(Program.InstallDirectory(args[1] + Path.DirectorySeparatorChar) == Path.GetFullPath(args[1]));
            Console.WriteLine("PASS drive-root versus ordinary absolute settings directory");
            return;
        }
        if (args.Length == 1 && args[0] == "--unicode-report")
        {
            Check(Program.ReportText("微软雅黑 / 细体") == "微软雅黑 / 细体");
            Check(Program.ReportText("Book \"A\"") == "Book \\u0022A\\u0022");
            Check(Program.ReportText("甲\\乙\n丙") == "甲\\u005c乙\\u000a丙");
            Console.WriteLine("PASS localized diagnostic strings and JSON escapes");
            return;
        }
        if (args.Length == 2 && args[0] == "--player-settings-merge")
        {
            MergeSettings(args[1]);
            return;
        }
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
        MissingSourcePreservesOriginal(args[0]);
        VerifyCounts();
        Console.WriteLine("19 profiles; invalid rejected; file restored; concurrent counters and private summary");
    }
}
