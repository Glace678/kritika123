// 【模块职责】用临时玩家设置验证热键保存、原生参数隔离和插拔电后的前台调度。
// 【上游入口与下游输出】与真实启动器源码一同编译，调用正式持久化与应用接口，返回检查结论。
// 【线程模型与不变量】只操作新建空目录和内存 XML，无 GUI、系统注册表、游戏进程或真实存档。
// 【安全修改指南】这是逻辑门禁；Win11 键盘焦点、实际 QoS 和真实电池仍须另测。
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Security.Cryptography;
using System.Text;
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
        L153Transactions(root);
        ManifestVerifierGate(root);
        return "LAUNCHER_CHOICES_OK: default-read=0 writes, off/on persisted, "
            + "game XML isolated, AC/thermal policy OK, L153 process boundary OK, L153 path guard OK, L153 atomic tx OK, L153 manifest gate OK";
    }

    public static string RunL153Gate(string root)
    {
        if (!Directory.Exists(root))
        {
            Directory.CreateDirectory(root);
        }
        ManifestVerifierGate(root);
        return "L153_MANIFEST_GATE_OK";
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

    private static void L153Transactions(string root)
    {
        string txDir = Path.Combine(root, "l153-tx");
        Directory.CreateDirectory(txDir);
        string beforeDiag = LocalFallbackDiagnostics.Summary();
        L153FaultDiagnostics.Reset();

        TestL153NormalAndStageRejections(txDir);
        TestL153DiskFullInjection(txDir);
        TestL153AvLockRetryAndTimeout(txDir);
        TestL153PostCommitRollback(txDir);
        TestL153StartupRecovery(txDir);
        TestL153MalformedXmlAndCorruptBackupRecovery(txDir);
        TestL153ReparsePointRejection(txDir);
        TestL153CrossVolumeRollbackFallback(txDir);

        string snapshot = L153FaultDiagnostics.FormatSnapshot();
        Need(!snapshot.Contains(txDir) && !snapshot.Contains("option.xml"),
             "L153 snapshot leaked local path");
        Need(LocalFallbackDiagnostics.Summary() == beforeDiag,
             "L153 transaction polluted LocalFallbackDiagnostics.Summary");
        L153FaultDiagnostics.Reset();
    }

    private static void TestL153NormalAndStageRejections(string txDir)
    {
        string target = Path.Combine(txDir, "option.xml");
        byte[] original = Encoding.UTF8.GetBytes("<Option version='1'/>");
        byte[] updated = Encoding.UTF8.GetBytes("<Option version='2'/>");
        byte[] brokenXml = Encoding.UTF8.GetBytes("<Option><Unclosed>");

        L153AtomicTransaction.Commit(
            target, original, L153AtomicTransaction.ComputeSha256(original),
            L153AtomicTransaction.ValidateXmlBytes);
        Need(BytesSame(File.ReadAllBytes(target), original), "L153 initial commit content mismatch");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 initial commit left residue");

        byte[] wrongHash = new byte[32];
        bool hashFailed = ExpectIoFailure(() => L153AtomicTransaction.Commit(
            target, updated, wrongHash, L153AtomicTransaction.ValidateXmlBytes));
        Need(hashFailed, "L153 hash mismatch did not fail");
        Need(BytesSame(File.ReadAllBytes(target), original), "L153 hash mismatch altered target");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_STAGE_HASH_MISMATCH) == 1L,
             "L153_TX_STAGE_HASH_MISMATCH not recorded");

        bool xmlFailed = ExpectIoFailure(() => L153AtomicTransaction.Commit(
            target, brokenXml, null, L153AtomicTransaction.ValidateXmlBytes));
        Need(xmlFailed, "L153 invalid XML did not fail");
        Need(BytesSame(File.ReadAllBytes(target), original), "L153 invalid XML altered target");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_STAGE_XML_INVALID) == 1L,
             "L153_TX_STAGE_XML_INVALID not recorded");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 stage rejection left residue");
    }

    private static void TestL153DiskFullInjection(string txDir)
    {
        string target = Path.Combine(txDir, "option.xml");
        byte[] original = File.ReadAllBytes(target);
        byte[] next = Encoding.UTF8.GetBytes("<Option version='3'/>");
        long beforeDiskFull = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_DISK_FULL);
        long beforeRollback = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK);

        bool fullFailed = ExpectIoFailure(() => L153AtomicTransaction.CommitInternal(
            target, next, null, L153AtomicTransaction.ValidateXmlBytes,
            (stage, dst, bak) =>
            {
                throw new IOException("simulated disk full", unchecked((int)0x80070070));
            },
            null));
        Need(fullFailed, "L153 disk full did not fail");
        Need(BytesSame(File.ReadAllBytes(target), original), "L153 disk full altered target");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_DISK_FULL) == beforeDiskFull + 1L,
             "L153_TX_DISK_FULL not recorded");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeRollback + 1L,
             "L153 disk full rollback not recorded");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 disk full left residue");
    }

    private static void TestL153AvLockRetryAndTimeout(string txDir)
    {
        string target = Path.Combine(txDir, "option.xml");
        byte[] original = File.ReadAllBytes(target);
        byte[] v4 = Encoding.UTF8.GetBytes("<Option version='4'/>");
        byte[] v5 = Encoding.UTF8.GetBytes("<Option version='5'/>");

        int transientCalls = 0;
        L153AtomicTransaction.CommitInternal(
            target, v4, null, L153AtomicTransaction.ValidateXmlBytes,
            (stage, dst, bak) =>
            {
                transientCalls++;
                if (transientCalls <= 2)
                {
                    throw new IOException("simulated AV lock", unchecked((int)0x80070020));
                }
                File.Replace(stage, dst, bak, true);
            },
            null);
        Need(transientCalls == 3, "L153 transient lock did not retry");
        Need(BytesSame(File.ReadAllBytes(target), v4), "L153 transient lock did not commit");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 transient lock left residue");

        long beforeTimeout = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_AV_LOCK_TIMEOUT);
        long beforeRollback = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK);
        int sustainedCalls = 0;
        bool lockedOut = ExpectIoFailure(() => L153AtomicTransaction.CommitInternal(
            target, v5, null, L153AtomicTransaction.ValidateXmlBytes,
            (stage, dst, bak) =>
            {
                sustainedCalls++;
                throw new IOException("sustained AV lock", unchecked((int)0x80070020));
            },
            null));
        Need(lockedOut && sustainedCalls == 5, "L153 sustained lock retry count mismatch");
        Need(BytesSame(File.ReadAllBytes(target), v4) && !BytesSame(v4, original),
             "L153 sustained lock altered target");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_AV_LOCK_TIMEOUT) == beforeTimeout + 1L,
             "L153_TX_AV_LOCK_TIMEOUT not recorded");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeRollback + 1L,
             "L153 sustained lock rollback not recorded");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 sustained lock left residue");
    }

    private static void TestL153PostCommitRollback(string txDir)
    {
        string target = Path.Combine(txDir, "option.xml");
        byte[] before = File.ReadAllBytes(target);
        byte[] next = Encoding.UTF8.GetBytes("<Option version='6'/>");
        long beforeRollback = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK);

        bool postFailed = ExpectIoFailure(() => L153AtomicTransaction.CommitInternal(
            target, next, null, L153AtomicTransaction.ValidateXmlBytes,
            null,
            path =>
            {
                throw new IOException("simulated post-commit failure");
            }));
        Need(postFailed, "L153 post-commit failure did not throw");
        Need(BytesSame(File.ReadAllBytes(target), before), "L153 post-commit rollback failed");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeRollback + 1L,
             "L153 post-commit rollback fault code missing");
        Need(Directory.GetFiles(txDir).Length == 1, "L153 post-commit rollback left residue");
    }

    private static void TestL153StartupRecovery(string txDir)
    {
        string recDir = Path.Combine(txDir, "recovery");
        Directory.CreateDirectory(recDir);
        string missingTarget = Path.Combine(recDir, "missing.xml");
        string emptyTarget = Path.Combine(recDir, "empty.xml");
        string healthyTarget = Path.Combine(recDir, "healthy.xml");
        byte[] missingBackup = Encoding.UTF8.GetBytes("<Option id='restored-missing'/>");
        byte[] emptyBackup = Encoding.UTF8.GetBytes("<Option id='restored-empty'/>");
        byte[] healthyBytes = Encoding.UTF8.GetBytes("<Option id='healthy'/>");

        File.WriteAllBytes(missingTarget + ".l153.bak.aaa111", missingBackup);
        File.WriteAllBytes(emptyTarget, new byte[0]);
        File.WriteAllBytes(emptyTarget + ".l153.bak.bbb222", emptyBackup);
        File.WriteAllBytes(healthyTarget, healthyBytes);
        File.WriteAllBytes(healthyTarget + ".l153.bak.ccc333", missingBackup);
        File.WriteAllBytes(Path.Combine(recDir, "orphan.xml.l153.stage.ddd444"), missingBackup);

        int restored = L153AtomicTransaction.RecoverPendingBackups(recDir);
        Need(restored == 2, "L153 startup recovery count mismatch");
        Need(BytesSame(File.ReadAllBytes(missingTarget), missingBackup), "missing target not restored");
        Need(BytesSame(File.ReadAllBytes(emptyTarget), emptyBackup), "empty target not restored");
        Need(BytesSame(File.ReadAllBytes(healthyTarget), healthyBytes), "healthy target overwritten");
        Need(Directory.GetFiles(recDir, "*.l153.*").Length == 0, "L153 recovery left residue");
    }

    private static void TestL153MalformedXmlAndCorruptBackupRecovery(string txDir)
    {
        string xmlDir = Path.Combine(txDir, "malformed-xml");
        Directory.CreateDirectory(xmlDir);
        string optionPath = Path.Combine(xmlDir, "option.xml");
        string backupPath = optionPath + ".l153.bak.test1";
        byte[] truncatedXml = Encoding.UTF8.GetBytes("<Option><Broken");
        byte[] validBackup = Encoding.UTF8.GetBytes("<Option><Ok value='1'/></Option>");
        File.WriteAllBytes(optionPath, truncatedXml);
        File.WriteAllBytes(backupPath, validBackup);

        long beforeOk = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK);
        int restored = L153AtomicTransaction.RecoverPendingBackups(xmlDir);
        Need(restored == 1, "non-zero truncated XML must be restored from valid backup");
        Need(BytesSame(File.ReadAllBytes(optionPath), validBackup), "restored XML bytes mismatch");
        Need(!File.Exists(backupPath), "valid backup must be cleaned after restore");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeOk + 1L,
             "L153_TX_ROLLBACK_OK must increment on malformed XML restore");

        string badBackupForHealthy = optionPath + ".l153.bak.bad1";
        File.WriteAllBytes(badBackupForHealthy, truncatedXml);
        int ignored = L153AtomicTransaction.RecoverPendingBackups(xmlDir);
        Need(ignored == 0, "healthy XML with corrupt backup must not restore");
        Need(BytesSame(File.ReadAllBytes(optionPath), validBackup), "healthy XML bytes must not be altered");

        string corruptDir = Path.Combine(txDir, "corrupt-both");
        Directory.CreateDirectory(corruptDir);
        string brokenTarget = Path.Combine(corruptDir, "launcher-player-video.xml");
        string corruptBackup = brokenTarget + ".l153.bak.bad2";
        byte[] corruptTargetBytes = Encoding.UTF8.GetBytes("<Option><Truncated");
        File.WriteAllBytes(brokenTarget, corruptTargetBytes);
        File.WriteAllBytes(corruptBackup, truncatedXml);
        long beforeFail = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_FAILED);
        int refused = L153AtomicTransaction.RecoverPendingBackups(corruptDir);
        Need(refused == 0, "corrupt XML backup must not overwrite target");
        Need(BytesSame(File.ReadAllBytes(brokenTarget), corruptTargetBytes), "corrupt backup altered target");
        Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_FAILED) == beforeFail + 1L,
             "corrupt XML backup must record L153_TX_ROLLBACK_FAILED");
    }

    private static void TestL153ReparsePointRejection(string txDir)
    {
        string rpDir = Path.Combine(txDir, "reparse-check");
        Directory.CreateDirectory(rpDir);
        string target = Path.Combine(rpDir, "option.xml");
        string backup = target + ".l153.bak.rp1";
        string stage = target + ".l153.stage.rp1";
        byte[] truncated = Encoding.UTF8.GetBytes("<Option><Broken");
        byte[] valid = Encoding.UTF8.GetBytes("<Option><Safe value='1'/></Option>");
        File.WriteAllBytes(target, truncated);
        File.WriteAllBytes(backup, valid);
        File.WriteAllBytes(stage, valid);

        long beforeFail = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_FAILED);
        try
        {
            L153AtomicTransaction.AttributeReaderOverride = delegate(string p)
            {
                bool mark = string.Equals(p, target, StringComparison.OrdinalIgnoreCase)
                    || string.Equals(p, stage, StringComparison.OrdinalIgnoreCase);
                return mark ? (FileAttributes.Normal | FileAttributes.ReparsePoint) : File.GetAttributes(p);
            };
            Need(ExpectIoFailure(() => L153AtomicTransaction.Commit(
                target, valid, null, L153AtomicTransaction.ValidateXmlBytes)),
                "CommitInternal must reject reparse point target");
            Need(L153AtomicTransaction.RecoverPendingBackups(rpDir) == 0,
                "RecoverPendingBackups must reject reparse point target");
            Need(BytesSame(File.ReadAllBytes(target), truncated), "reparse target was modified");
            Need(File.Exists(backup) && File.Exists(stage), "reparse backup/stage was deleted");
            Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_FAILED) >= beforeFail + 2L,
                "reparse point rejection must record L153_TX_ROLLBACK_FAILED");

            L153AtomicTransaction.AttributeReaderOverride = delegate(string p)
            {
                bool isDir = string.Equals(p, rpDir, StringComparison.OrdinalIgnoreCase);
                return isDir ? (FileAttributes.Directory | FileAttributes.ReparsePoint) : File.GetAttributes(p);
            };
            Need(ExpectIoFailure(() => L153AtomicTransaction.Commit(
                target, valid, null, L153AtomicTransaction.ValidateXmlBytes)),
                "CommitInternal must reject reparse point parent directory");
            Need(L153AtomicTransaction.RecoverPendingBackups(rpDir) == 0,
                "RecoverPendingBackups must reject reparse point baseDir");
        }
        finally
        {
            L153AtomicTransaction.AttributeReaderOverride = null;
        }
        AssertRunEntryBoundarySkipsRecovery(rpDir, target, backup, truncated);
    }

    private static void AssertRunEntryBoundarySkipsRecovery(
        string rpDir, string target, string backup, byte[] truncated)
    {
        StringWriter err = new StringWriter();
        int exitCode = Program.RunEntry(
            rpDir, new string[] { "--self-test", "--self-test-out", @"..\..\escape.json" }, err);
        Need(exitCode == 9, "RunEntry must return 9 on boundary failure");
        Need(File.Exists(backup) && BytesSame(File.ReadAllBytes(target), truncated),
             "RunEntry must not trigger recovery when boundary guard fails");
    }

    private static void TestL153CrossVolumeRollbackFallback(string txDir)
    {
        string xvolDir = Path.Combine(txDir, "cross-volume");
        Directory.CreateDirectory(xvolDir);
        string target = Path.Combine(xvolDir, "option.xml");
        string backup = target + ".l153.bak.xvol1";
        byte[] truncated = Encoding.UTF8.GetBytes("<Option><Broken");
        byte[] valid = Encoding.UTF8.GetBytes("<Option><CrossVolume value='1'/></Option>");
        File.WriteAllBytes(target, truncated);
        File.WriteAllBytes(backup, valid);

        long beforeOk = L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK);
        try
        {
            L153AtomicTransaction.RestoreReplaceOverride = delegate(string src, string dst)
            {
                throw new PlatformNotSupportedException("simulated non-NTFS volume");
            };
            int restored = L153AtomicTransaction.RecoverPendingBackups(xvolDir);
            Need(restored == 1, "cross-volume fallback must restore backup");
            Need(BytesSame(File.ReadAllBytes(target), valid), "cross-volume restored bytes mismatch");
            Need(!File.Exists(backup), "cross-volume fallback must clean backup after SHA-256 verify");
            Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeOk + 1L,
                 "cross-volume fallback must record L153_TX_ROLLBACK_OK");

            byte[] next = Encoding.UTF8.GetBytes("<Option><CrossVolume value='2'/></Option>");
            bool postFailed = ExpectIoFailure(() => L153AtomicTransaction.CommitInternal(
                target, next, null, L153AtomicTransaction.ValidateXmlBytes, null,
                delegate(string p) { throw new IOException("simulated post-commit verify failure"); }));
            Need(postFailed, "post-commit failure must still throw");
            Need(BytesSame(File.ReadAllBytes(target), valid), "post-commit cross-volume rollback failed");
            Need(L153FaultDiagnostics.CountOf(L153FaultCode.L153_TX_ROLLBACK_OK) == beforeOk + 2L,
                 "post-commit cross-volume rollback must record L153_TX_ROLLBACK_OK");
        }
        finally
        {
            L153AtomicTransaction.RestoreReplaceOverride = null;
        }
    }

    private static bool ExpectIoFailure(Action action)
    {
        try
        {
            action();
            return false;
        }
        catch (IOException)
        {
            return true;
        }
    }

    private static bool BytesSame(byte[] left, byte[] right)
    {
        if (left == null || right == null || left.Length != right.Length)
        {
            return false;
        }
        for (int index = 0; index < left.Length; index++)
        {
            if (left[index] != right[index])
            {
                return false;
            }
        }
        return true;
    }

    private static RSACryptoServiceProvider CreateTestRsa()
    {
        if (Environment.OSVersion.Platform == PlatformID.Win32NT)
        {
            return new RSACryptoServiceProvider(2048, new CspParameters(24));
        }
        return new RSACryptoServiceProvider(2048);
    }

    private static void WriteSig(RSACryptoServiceProvider rsa, string filePath)
    {
        using (SHA256Managed sha = new SHA256Managed())
        {
            byte[] sig = rsa.SignData(File.ReadAllBytes(filePath), sha);
            File.WriteAllText(filePath + ".sig", Convert.ToBase64String(sig), Encoding.ASCII);
        }
    }

    private static void ManifestVerifierGate(string root)
    {
        string gateRoot = Path.Combine(root, "l153-gate");
        Directory.CreateDirectory(gateRoot);
        using (RSACryptoServiceProvider rsa = CreateTestRsa())
        {
            L153TrustConfig cfg = new L153TrustConfig();
            cfg.RsaPublicKeyXml = rsa.ToXmlString(false);
            cfg.ResourceAssembly = null;
            TestEcoVramGate(Path.Combine(gateRoot, "eco"), rsa, cfg);
            TestFastOverlayGate(Path.Combine(gateRoot, "fast"), rsa, cfg);
            TestProfileAndReparseGate(Path.Combine(gateRoot, "profiles-case"), cfg);
        }
    }

    private static void TestEcoVramGate(string workRoot, RSACryptoServiceProvider rsa, L153TrustConfig cfg)
    {
        string ecoDir = Path.Combine(workRoot, "fast_overlay_eco_vram");
        string texDir = Path.Combine(ecoDir, "Textures");
        Directory.CreateDirectory(texDir);
        string ddsPath = Path.Combine(texDir, "hero.dds");
        byte[] ddsBytes = new byte[] { 0x44, 0x44, 0x53, 0x20, 0x7C, 0x00, 0x00, 0x00 };
        File.WriteAllBytes(ddsPath, ddsBytes);
        string ddsHash = L153ManifestVerifier.ComputeFileSha256(ddsPath);
        string manifestPath = Path.Combine(ecoDir, "eco_vram.manifest.json");
        string manifestJson = "{\"schema\":\"kritika.eco_vram_overlay.v1\",\"files\":[{\"path\":\"Textures/hero.dds\",\"eco_sha256\":\"" + ddsHash + "\"}]}\n";
        File.WriteAllText(manifestPath, manifestJson, new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "unsigned eco manifest must fail");
        WriteSig(rsa, manifestPath);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).Ok, "signed eco overlay must pass");
        ddsBytes[7] ^= 0xFF;
        File.WriteAllBytes(ddsPath, ddsBytes);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "tampered DDS must fail with L153_ECO_OVERLAY_HASH_MISMATCH");
        ddsBytes[7] ^= 0xFF;
        File.WriteAllBytes(ddsPath, ddsBytes);
        string extraPath = Path.Combine(ecoDir, "undeclared.dds");
        File.WriteAllBytes(extraPath, ddsBytes);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "undeclared extra file in eco overlay must fail");
        File.Delete(extraPath);
        string badPathJson = "{\"files\":[{\"path\":\"../escape.dds\",\"eco_sha256\":\"" + ddsHash + "\"}]}";
        File.WriteAllText(manifestPath, badPathJson, new UTF8Encoding(false));
        WriteSig(rsa, manifestPath);
        Need(L153ManifestVerifier.VerifyEcoVramOverlay(workRoot, cfg).ErrorCode == L153ErrorCodes.EcoOverlayHashMismatch,
             "parent path traversal must fail");
    }

    private static void TestFastOverlayGate(string workRoot, RSACryptoServiceProvider rsa, L153TrustConfig cfg)
    {
        string fastDir = Path.Combine(workRoot, "fast_overlay_p4");
        Directory.CreateDirectory(fastDir);
        string xmlPath = Path.Combine(fastDir, "DefaultHigh.xml");
        File.WriteAllText(xmlPath, "<allm><Option /></allm>", new UTF8Encoding(false));
        string xmlHash = L153ManifestVerifier.ComputeFileSha256(xmlPath);
        string listPath = Path.Combine(fastDir, "fast_overlay.files.sha256");
        File.WriteAllText(listPath, xmlHash + "  DefaultHigh.xml\n", Encoding.ASCII);
        string metaPath = Path.Combine(fastDir, "fast_overlay.manifest.json");
        File.WriteAllText(metaPath, "{\"schema\":1}\n", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "unsigned fast_overlay.files.sha256 must fail");
        WriteSig(rsa, listPath);
        WriteSig(rsa, metaPath);
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).Ok, "signed fast overlay + manifest.json must pass");
        File.WriteAllText(metaPath, "{\"schema\":999}\n", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "tampered fast_overlay.manifest.json must not be exempted");
        WriteSig(rsa, metaPath);
        File.WriteAllText(xmlPath, "<allm><Option tampered=\"1\"/></allm>", new UTF8Encoding(false));
        string forgedHash = L153ManifestVerifier.ComputeFileSha256(xmlPath);
        File.Delete(listPath + ".sig");
        File.WriteAllText(listPath, forgedHash + "  DefaultHigh.xml\n", Encoding.ASCII);
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, cfg).ErrorCode == L153ErrorCodes.ManifestSigInvalid,
             "simultaneously tampered file and unsigned list must fail");
        L153TrustConfig pinnedCfg = new L153TrustConfig();
        pinnedCfg.RsaPublicKeyXml = cfg.RsaPublicKeyXml;
        pinnedCfg.PinnedManifestHashes.Add(L153ManifestVerifier.ComputeFileSha256(listPath));
        Need(L153ManifestVerifier.VerifyFastOverlay(workRoot, true, pinnedCfg).Ok, "pinned root hash mode must pass");
    }

    private static void TestProfileAndReparseGate(string workRoot, L153TrustConfig cfg)
    {
        string profilesDir = Path.Combine(workRoot, "profiles");
        string p9Dir = Path.Combine(profilesDir, "p9");
        Directory.CreateDirectory(p9Dir);
        string injectedRoot = Path.Combine(profilesDir, "desktop-high-144hz.xml");
        File.WriteAllText(injectedRoot, "<KritikaProfile name=\"desktop-high-144hz\"><Option><Shadow value=\"999\"/></Option></KritikaProfile>", new UTF8Encoding(false));
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, cfg).ErrorCode == L153ErrorCodes.ProfileTampered,
             "tampered local profiles/desktop-high-144hz.xml must fail with L153_PROFILE_TAMPERED");
        File.Delete(injectedRoot);
        string validP9 = Path.Combine(p9Dir, "desktop-high-144hz.xml");
        string dummyXml = "<KritikaProfile name=\"desktop-high-144hz\" warmupMiB=\"512\"/>";
        File.WriteAllText(validP9, dummyXml, new UTF8Encoding(false));
        L153TrustConfig pinnedProfileCfg = new L153TrustConfig();
        pinnedProfileCfg.ResourceAssembly = null;
        pinnedProfileCfg.PinnedProfileHashes["p9/desktop-high-144hz.xml"] = L153ManifestVerifier.ComputeFileSha256(validP9);
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, pinnedProfileCfg).Ok, "matching pinned profile must pass");
        pinnedProfileCfg.AttributeReader = delegate(string p)
        {
            return string.Equals(p, validP9, StringComparison.OrdinalIgnoreCase)
                ? (FileAttributes.Normal | FileAttributes.ReparsePoint)
                : File.GetAttributes(p);
        };
        Need(L153ManifestVerifier.VerifyLocalProfiles(workRoot, pinnedProfileCfg).ErrorCode == L153ErrorCodes.ReparsePointDenied,
             "reparse point on local profile must be blocked");
    }
}
}
