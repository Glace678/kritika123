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
        return "LAUNCHER_CHOICES_OK: default-read=0 writes, off/on persisted, "
            + "game XML isolated, AC/thermal policy OK, L153 process boundary OK";
    }

    private static void ExpectBoundaryCode(Action action, string expectedCode, string detail)
    {
        try
        {
            action();
        }
        catch (L153BoundaryViolationException error)
        {
            Need(error.Code == expectedCode && error.Message.StartsWith(expectedCode + ":", StringComparison.Ordinal),
                 detail + " (got " + error.Code + ")");
            return;
        }
        throw new InvalidOperationException("expected " + expectedCode + ": " + detail);
    }

    private static void ProcessBoundaryGuard(string root)
    {
        ProcessBoundaryArgumentEscaping(root);
        ProcessBoundaryReparsePoints(root);
        ProcessBoundaryScriptAndExecutable(root);
    }

    private static void ProcessBoundaryArgumentEscaping(string root)
    {
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("") == "\"\"", "empty arg quoting");
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("plain") == "plain", "plain arg quoting");
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("a b") == "\"a b\"", "space arg quoting");
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("a\"b") == "\"a\\\"b\"", "quote arg escaping");
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("a\\\"b") == "\"a\\\\\\\"b\"", "bs+quote escaping");
        Need(L153ProcessBoundaryGuard.QuoteWin32Argument("C:\\dir with space\\") == "\"C:\\dir with space\\\\\"",
             "trailing backslash doubling");
        string cleanDir = Path.Combine(root, "l153-clean");
        Directory.CreateDirectory(cleanDir);
        L153ProcessBoundaryGuard.VerifyBeforeLaunch(cleanDir, new string[] { "--profile", "existing" });
        string[][] maliciousArgs = new string[][]
        {
            new string[] { "--profile", "existing\" --evil" },
            new string[] { "--perf-trace", "C:\\tmp\\trace\\" },
            new string[] { "--profile", "existing;calc" },
            new string[] { "--profile", "existing&whoami" },
            new string[] { "--profile", "existing|out-file" },
            new string[] { "--profile", "$(calc)" },
            new string[] { "--profile", "existing\ncalc" }
        };
        for (int i = 0; i < maliciousArgs.Length; i++)
        {
            string[] current = maliciousArgs[i];
            ExpectBoundaryCode(
                delegate { L153ProcessBoundaryGuard.VerifyBeforeLaunch(cleanDir, current); },
                L153ProcessBoundaryGuard.CodeArgEscapeBlocked, "malicious arg case " + i);
        }
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.ValidateDirectorySafeForProcess(cleanDir + "\"bad"); },
            L153ProcessBoundaryGuard.CodeArgEscapeBlocked, "quote in root dir");
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.ValidateDirectorySafeForProcess(cleanDir + "\nbad"); },
            L153ProcessBoundaryGuard.CodeArgEscapeBlocked, "newline in root dir");
    }

    private static void ProcessBoundaryReparsePoints(string root)
    {
        string targetDir = Path.Combine(root, "l153-reparse-target");
        Directory.CreateDirectory(targetDir);
        string[] guardedNames = new string[]
        {
            "launcher-player-video.xml",
            "launcher-player-video.xml.edit-lock",
            "option.xml",
            "Resource"
        };
        for (int i = 0; i < guardedNames.Length; i++)
        {
            string sandbox = Path.Combine(root, "l153-reparse-" + i);
            Directory.CreateDirectory(sandbox);
            string linkPath = Path.Combine(sandbox, guardedNames[i]);
            CreateReparsePointForTest(linkPath, targetDir);
            ExpectBoundaryCode(
                delegate { L153ProcessBoundaryGuard.VerifyBeforeLaunch(sandbox, new string[0]); },
                L153ProcessBoundaryGuard.CodeProcReparseBlocked, "reparse point on " + guardedNames[i]);
        }
    }

    private static void CreateReparsePointForTest(string linkPath, string targetDir)
    {
        ProcessStartInfo psi = new ProcessStartInfo();
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        if (Environment.OSVersion.Platform == PlatformID.Win32NT)
        {
            psi.FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "cmd.exe");
            psi.Arguments = "/c mklink /J " + L153ProcessBoundaryGuard.QuoteWin32Argument(linkPath) + " "
                + L153ProcessBoundaryGuard.QuoteWin32Argument(targetDir);
        }
        else
        {
            psi.FileName = "/bin/ln";
            psi.Arguments = "-s " + L153ProcessBoundaryGuard.QuoteWin32Argument(targetDir) + " "
                + L153ProcessBoundaryGuard.QuoteWin32Argument(linkPath);
        }
        using (Process proc = Process.Start(psi))
        {
            Need(proc != null, "failed to launch symlink helper");
            proc.WaitForExit();
            Need(proc.ExitCode == 0, "failed to create test reparse point: " + linkPath);
        }
        Need(L153ProcessBoundaryGuard.IsReparsePoint(linkPath), "created test link not detected as reparse point");
    }

    private static void ProcessBoundaryScriptAndExecutable(string root)
    {
        string scriptRoot = Path.Combine(root, "l153-script-check");
        string toolsDir = Path.Combine(scriptRoot, "tools");
        Directory.CreateDirectory(toolsDir);
        string[] comboArgs = new string[] { "--p6-combo", "--profile", "flagship-144hz-rtx" };
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.VerifyBeforeLaunch(scriptRoot, comboArgs); },
            L153ProcessBoundaryGuard.CodeScriptHashMismatch, "missing p6-combo.ps1");
        File.WriteAllText(Path.Combine(toolsDir, "p6-combo.ps1"), "Write-Host 'tampered'");
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.VerifyBeforeLaunch(scriptRoot, comboArgs); },
            L153ProcessBoundaryGuard.CodeScriptHashMismatch, "tampered p6-combo.ps1");
        string expectedExplorer =
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), "explorer.exe");
        string resolved = L153ProcessBoundaryGuard.ResolveSystemExecutable("explorer.exe");
        Need(string.Equals(resolved, expectedExplorer, StringComparison.OrdinalIgnoreCase),
             "explorer.exe must bind to Windows directory");
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.ResolveSystemExecutable("..\\explorer.exe"); },
            L153ProcessBoundaryGuard.CodeArgEscapeBlocked, "relative explorer.exe rejected");
        ExpectBoundaryCode(
            delegate { L153ProcessBoundaryGuard.ResolveSystemExecutable("cmd.exe"); },
            L153ProcessBoundaryGuard.CodeArgEscapeBlocked, "unlisted executable rejected");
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
}
}
