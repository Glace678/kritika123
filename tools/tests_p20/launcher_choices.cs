// 【模块职责】用临时玩家设置验证热键保存、原生参数隔离和插拔电后的前台调度。
// 【上游入口与下游输出】与真实启动器源码一同编译，调用正式持久化与应用接口，返回检查结论。
// 【线程模型与不变量】只操作新建空目录和内存 XML，无 GUI、系统注册表、游戏进程或真实存档。
// 【安全修改指南】这是逻辑门禁；Win11 键盘焦点、实际 QoS 和真实电池仍须另测。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Xml;

namespace KritikaOfflineLauncher
{
public static class P20LauncherChoicesRegression
{
    private static void Need(bool value, string message)
    {
        if (!value)
        {
            throw new InvalidOperationException(message);
        }
    }

    // Optional live WinForms regression; the ordinary Run below still opens no windows.
    public static void VerifyRetiredShortcut(System.Windows.Forms.ToolStripMenuItem shortcut, string root)
    {
        Need(!shortcut.Enabled, "the retired target still accepts menu changes");
        Need(!shortcut.Checked, "the retired target still claims the session shortcut");
        Need(PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)),
             "ending a game changed the next launch preference");
    }

    public static string Run(string root)
    {
        if (Directory.Exists(root))
        {
            throw new IOException("test output must be new");
        }
        Directory.CreateDirectory(root);
        var choices = PlayerVideoChoices.Read(root);
        Need(PlayerVideoChoices.ShortcutEnabled(choices), "absent preference should default on");
        Need(Directory.GetFiles(root).Length == 0, "reading a default must not write");
        var native = new XmlDocument();
        native.LoadXml("<Option><Preserved type='wstring' value='fixture'/></Option>");
        string before = native.OuterXml;
        choices[PlayerVideoChoices.ShortcutKey] = "0";
        PlayerVideoChoices.Write(root, choices);
        Need(!PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)), "off failed to persist");
        Need(!PlayerVideoChoices.Apply(root, native.DocumentElement) && native.OuterXml == before,
             "launcher-only value was written into native game XML");
        choices["ForegroundMaxFrameRate"] = "60";
        choices[PlayerVideoChoices.ShortcutKey] = "1";
        PlayerVideoChoices.Write(root, choices);
        Need(PlayerVideoChoices.ShortcutEnabled(PlayerVideoChoices.Read(root)), "on failed to persist");
        Need(PlayerVideoChoices.Apply(root, native.DocumentElement), "actual native selection not applied");
        Need(native.SelectSingleNode("/Option/ForegroundMaxFrameRate/@value").Value == "60"
             && native.SelectSingleNode("/Option/ForegroundSettingsHotkey") == null
             && native.SelectSingleNode("/Option/Preserved/@value").Value == "fixture", "native values changed");
        Need(!PlayerVideoChoices.Apply(root, native.DocumentElement), "unchanged settings rewrote DOM");
        Need(Directory.GetFiles(root).Length == 1, "temp/backup retained");
        OptionalFiles(root);
        Power();
        FrameTails();
        ProcessBoundaryGuard(root);
        CliPathGuard(root);
        return "LAUNCHER_CHOICES_OK: default-read=0 writes, off/on persisted, "
            + "game XML isolated, AC/thermal policy OK, L153 process boundary OK, L153 path guard OK";
    }

    private static void OptionalFiles(string root)
    {
        string isolated = Path.Combine(root, "optional-file-types");
        Directory.CreateDirectory(isolated);
        string userFile = Path.Combine(isolated, "launcher-player-video.xml");
        Directory.CreateDirectory(userFile);
        bool playerRefused = RefusedExistingDirectory(() => PlayerVideoChoices.Read(isolated));
        string profile = PicturePreset.All[0].Name + ".xml";
        string localPreset = Path.Combine(isolated, "profiles", "p9", profile);
        Directory.CreateDirectory(localPreset);
        bool presetRefused = RefusedExistingDirectory(() => PicturePreset.All[0].Read(isolated));
        Need(playerRefused && presetRefused,
             "existing directory was treated as absent: player=" + playerRefused + ", preset=" + presetRefused);
        Need(Directory.Exists(userFile) && Directory.Exists(localPreset), "read replaced an existing path");
    }

    private static bool RefusedExistingDirectory(Action read)
    {
        try
        {
            read();
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return true;
        }
        catch (FileNotFoundException)
        {
            // A missing embedded fallback is not a refusal of the existing local directory.
            return false;
        }
    }

    private static void FrameTails()
    {
        var tail = new FrameTimeTail();
        int length = 40001;
        var all = new double[length];
        for (int index = 0; index < length; index++)
        {
            double ms = 1.0 + ((long)index * 1907 % 251) * .125;
            all[index] = ms;
            tail.Add(ms);
        }
        Need(tail.Count == length && tail.Retained == 10000, "frame retention is bounded");
        Array.Sort(all);
        tail.SortRetained();
        foreach (double fraction in new double[] { .01, .001 })
        {
            int needed = (int)Math.Ceiling(fraction * length);
            double sum = 0;
            for (int offset = 0; offset < needed; offset++)
            {
                sum += all[length - 1 - offset];
            }
            Need(tail.SlowFraction(fraction) == 1000 * needed / sum, "exact descending slow tail");
        }
    }

    private static void Power()
    {
        bool battery = false;
        int[] samples = { 1, 0, 255, 1, 255, 0, 1 };
        bool[] expected = { false, true, true, false, false, true, false };
        for (int i = 0; i < samples.Length; i++)
        {
            battery = PacingPower.OnBattery(battery, samples[i]);
            Need(battery == expected[i], "power sample " + i);
        }
        Need(PacingPower.ForegroundPriority(false, 0) == ProcessPriorityClass.High, "cold AC");
        Need(PacingPower.ForegroundPriority(true, 0) == ProcessPriorityClass.AboveNormal, "battery");
        Need(PacingPower.ForegroundPriority(false, 2) == ProcessPriorityClass.AboveNormal, "hot AC");
    }

    private static void CliPathGuard(string root)
    {
        string guardRoot = Path.Combine(root, "l153-guard");
        Directory.CreateDirectory(guardRoot);
        string optionPath = Path.Combine(guardRoot, "option.xml");
        byte[] originalOption = new byte[] { 0xFF, 0xFE, 0x3C, 0x00, 0x6F, 0x00, 0x3E, 0x00 };
        File.WriteAllBytes(optionPath, originalOption);

        AssertBlockedEntry(guardRoot, new string[] { "--self-test", "--self-test-out", @"..\..\evil.json" },
                           L153PathGuard.FaultTraversalBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--self-test", "--self-test-out", "option.xml" },
                           L153PathGuard.FaultOverwriteBlocked);
        AssertBytesEqual(originalOption, File.ReadAllBytes(optionPath), "option.xml bytes mutated");

        AssertBlockedEntry(guardRoot, new string[] { "--perf-diagnose-out", @"\\attacker\share\out.json" },
                           L153PathGuard.FaultUncOrDeviceBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--perf-diagnose-out", @"C:\Windows\Temp\x.json" },
                           L153PathGuard.FaultTraversalBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--compat-report-out", @"\\?\C:\Windows\Temp\x.json" },
                           L153PathGuard.FaultUncOrDeviceBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--perf-trace", "CON.log" },
                           L153PathGuard.FaultUncOrDeviceBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--self-test-out", "bad\0path.json" },
                           L153PathGuard.FaultEmptyOrInvalid);
        AssertBlockedEntry(guardRoot, new string[] { "--p9-frame-report", @"..\secret.txt", "out.json" },
                           L153PathGuard.FaultTraversalBlocked);
        AssertBlockedEntry(guardRoot, new string[] { "--p9-frame-report", "option.xml", "option.xml" },
                           L153PathGuard.FaultOverwriteBlocked);

        AssertConfinedAllowed(guardRoot);
        AssertReparsePointBlocked(guardRoot);
    }

    private static void AssertBlockedEntry(string root, string[] args, string expectedFault)
    {
        StringWriter err = new StringWriter();
        int exitCode = Program.RunEntry(root, args, err);
        string output = err.ToString().Trim();
        Need(exitCode == 9, "expected exit code 9 for " + expectedFault + ", got " + exitCode);
        Need(output == expectedFault, "expected fault " + expectedFault + ", got " + output);
    }

    private static void AssertConfinedAllowed(string guardRoot)
    {
        string rel = L153PathGuard.ResolveConfinedPath(guardRoot, Path.Combine("reports", "self-test.json"), false);
        string expectedRel = Path.GetFullPath(Path.Combine(guardRoot, Path.Combine("reports", "self-test.json")));
        Need(string.Equals(rel, expectedRel, StringComparison.OrdinalIgnoreCase), "relative confined path mismatch");

        string abs = L153PathGuard.ResolveConfinedPath(guardRoot, Path.Combine(guardRoot, "healthy.json"), false);
        string expectedAbs = Path.GetFullPath(Path.Combine(guardRoot, "healthy.json"));
        Need(string.Equals(abs, expectedAbs, StringComparison.OrdinalIgnoreCase), "absolute confined path mismatch");

        string existingIn = L153PathGuard.ResolveConfinedPath(guardRoot, "option.xml", true);
        Need(string.Equals(existingIn, Path.GetFullPath(Path.Combine(guardRoot, "option.xml")),
             StringComparison.OrdinalIgnoreCase), "existing input path should be allowed");
    }

    private static void AssertReparsePointBlocked(string guardRoot)
    {
        string outside = Path.Combine(Path.GetTempPath(), "l153-outside-" + Guid.NewGuid().ToString("N"));
        string linkDir = Path.Combine(guardRoot, "escape-link");
        Directory.CreateDirectory(outside);
        try
        {
            bool created = TryCreateDirectoryLink(linkDir, outside);
            Need(created, "failed to create test directory link/junction for reparse-point verification");
            AssertBlockedEntry(guardRoot, new string[] { "--self-test", "--self-test-out",
                               Path.Combine("escape-link", "out.json") },
                               L153PathGuard.FaultSymlinkBlocked);
            Need(!File.Exists(Path.Combine(outside, "out.json")), "reparse-point target received write");
        }
        finally
        {
            if (Directory.Exists(linkDir))
            {
                Directory.Delete(linkDir);
            }
            if (Directory.Exists(outside))
            {
                Directory.Delete(outside, true);
            }
        }
    }

    private static bool TryCreateDirectoryLink(string linkPath, string targetPath)
    {
        bool isWindows = Environment.OSVersion.Platform == PlatformID.Win32NT;
        ProcessStartInfo start = new ProcessStartInfo();
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        if (isWindows)
        {
            start.FileName = "cmd.exe";
            start.Arguments = "/c mklink /J \"" + linkPath + "\" \"" + targetPath + "\"";
        }
        else
        {
            start.FileName = "/bin/ln";
            start.Arguments = "-s \"" + targetPath + "\" \"" + linkPath + "\"";
        }

        using (Process proc = Process.Start(start))
        {
            proc.WaitForExit(10000);
            return proc.ExitCode == 0;
        }
    }

    private static void AssertBytesEqual(byte[] expected, byte[] actual, string message)
    {
        Need(expected.Length == actual.Length, message);
        for (int i = 0; i < expected.Length; i++)
        {
            Need(expected[i] == actual[i], message);
        }
    }
}
}
