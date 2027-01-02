// 【模块职责】两阶段原子文件事务、有界退避替换、自动回滚与脱敏结构化故障码诊断。
// 【上游入口与下游输出】供启动器主入口恢复崩溃残留及配置落盘调用；输出固定故障码计数，不改动 FallbackDiagnostics 契约。
// 【线程模型与不变量】故障计数使用原子长整型；暂存与备份位于目标同目录，提交失败必保证原目标字节完整并清理残片。
// 【安全修改指南（供人类与轻量 AI 阅读）】严格遵守 C# 5.0 语法；禁止在诊断快照中输出磁盘路径或原始异常文本。
using System;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Xml;

namespace KritikaOfflineLauncher
{
public enum L153FaultCode
{
    L153_TX_STAGE_HASH_MISMATCH = 0,
    L153_TX_STAGE_XML_INVALID = 1,
    L153_TX_DISK_FULL = 2,
    L153_TX_AV_LOCK_TIMEOUT = 3,
    L153_TX_ROLLBACK_OK = 4,
    L153_TX_ROLLBACK_FAILED = 5,
    Count = 6
}

public static class L153FaultDiagnostics
{
    private static readonly string[] Names = new string[]
    {
        "L153_TX_STAGE_HASH_MISMATCH", "L153_TX_STAGE_XML_INVALID", "L153_TX_DISK_FULL",
        "L153_TX_AV_LOCK_TIMEOUT", "L153_TX_ROLLBACK_OK", "L153_TX_ROLLBACK_FAILED"
    };
    private static readonly long[] Counts = new long[(int)L153FaultCode.Count];

    public static void Record(L153FaultCode code)
    {
        Interlocked.Increment(ref Counts[ValidateCode(code)]);
    }

    public static long CountOf(L153FaultCode code)
    {
        return Interlocked.Read(ref Counts[ValidateCode(code)]);
    }

    public static void Reset()
    {
        for (int index = 0; index < Counts.Length; index++)
        {
            Interlocked.Exchange(ref Counts[index], 0L);
        }
    }

    public static string FormatSnapshot()
    {
        StringBuilder builder = new StringBuilder();
        for (int index = 0; index < Counts.Length; index++)
        {
            long count = Interlocked.Read(ref Counts[index]);
            if (count > 0L)
            {
                if (builder.Length > 0)
                {
                    builder.Append("\r\n");
                }
                builder.Append(Names[index]).Append("=").Append(count.ToString(CultureInfo.InvariantCulture));
            }
        }
        return builder.Length == 0 ? "L153_FAULTS:NONE" : builder.ToString();
    }

    private static int ValidateCode(L153FaultCode code)
    {
        int index = (int)code;
        if (index < 0 || index >= Counts.Length)
        {
            throw new ArgumentOutOfRangeException("code");
        }
        return index;
    }
}

public static class L153AtomicTransaction
{
    private const string StageMarker = ".l153.stage.";
    private const string BackupMarker = ".l153.bak.";
    private const int HResultAccessDenied = unchecked((int)0x80070005);
    private const int HResultSharingViolation = unchecked((int)0x80070020);
    private const int HResultLockViolation = unchecked((int)0x80070021);
    private const int HResultHandleDiskFull = unchecked((int)0x80070027);
    private const int HResultDiskFull = unchecked((int)0x80070070);
    private static readonly int[] RetryBackoffMs = new int[] { 20, 50, 100, 200 };
    internal static Func<string, FileAttributes> AttributeReaderOverride { get; set; }
    internal static Action<string, string> RestoreReplaceOverride { get; set; }

    internal static bool HasReparsePoint(string path)
    {
        if (string.IsNullOrEmpty(path))
        {
            return false;
        }
        try
        {
            FileAttributes attrs = AttributeReaderOverride != null
                ? AttributeReaderOverride(path)
                : File.GetAttributes(path);
            return attrs != (FileAttributes)(-1) && (attrs & FileAttributes.ReparsePoint) != 0;
        }
        catch (FileNotFoundException)
        {
            return false;
        }
        catch (DirectoryNotFoundException)
        {
            return false;
        }
        catch (IOException)
        {
            return true;
        }
        catch (UnauthorizedAccessException)
        {
            return true;
        }
    }

    public static byte[] ComputeSha256(byte[] data)
    {
        if (data == null)
        {
            throw new ArgumentNullException("data");
        }
        using (SHA256 sha = SHA256.Create())
        {
            return sha.ComputeHash(data);
        }
    }

    public static bool ValidateXmlBytes(byte[] data)
    {
        if (data == null || data.Length == 0)
        {
            return false;
        }
        try
        {
            XmlReaderSettings settings = new XmlReaderSettings();
            settings.DtdProcessing = DtdProcessing.Prohibit;
            settings.XmlResolver = null;
            using (MemoryStream stream = new MemoryStream(data, false))
            using (XmlReader reader = XmlReader.Create(stream, settings))
            {
                XmlDocument document = new XmlDocument();
                document.XmlResolver = null;
                document.Load(reader);
                return document.DocumentElement != null;
            }
        }
        catch (XmlException) { return false; }
        catch (InvalidOperationException) { return false; }
    }

    public static void Commit(
        string targetPath, byte[] payload, byte[] expectedSha256, Func<byte[], bool> validator)
    {
        CommitInternal(targetPath, payload, expectedSha256, validator, null, null);
    }

    internal static void CommitInternal(
        string targetPath, byte[] payload, byte[] expectedSha256, Func<byte[], bool> validator,
        Action<string, string, string> replaceOverride, Action<string> postCommitVerify)
    {
        if (string.IsNullOrEmpty(targetPath))
        {
            throw new ArgumentException("Target path is required.", "targetPath");
        }
        if (payload == null)
        {
            throw new ArgumentNullException("payload");
        }
        string fullTarget = Path.GetFullPath(targetPath);
        string parentDir = Path.GetDirectoryName(fullTarget);
        string token = Guid.NewGuid().ToString("N");
        string stagePath = fullTarget + StageMarker + token;
        string backupPath = fullTarget + BackupMarker + token;
        if (HasReparsePoint(parentDir) || HasReparsePoint(fullTarget) ||
            HasReparsePoint(stagePath) || HasReparsePoint(backupPath))
        {
            throw new IOException("L153 reparse point denied.");
        }
        byte[] digest = expectedSha256 != null ? expectedSha256 : ComputeSha256(payload);
        WriteAndVerifyStage(stagePath, payload, digest, validator);
        ReplaceWithBackoff(stagePath, fullTarget, backupPath, replaceOverride);
        FinalizeOrRollback(stagePath, fullTarget, backupPath, postCommitVerify);
    }

    public static int RecoverPendingBackups(string baseDir)
    {
        if (string.IsNullOrEmpty(baseDir) || !Directory.Exists(baseDir))
        {
            return 0;
        }
        if (HasReparsePoint(baseDir))
        {
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_ROLLBACK_FAILED);
            return 0;
        }
        string[] stages = SafeGetFiles(baseDir, "*" + StageMarker + "*");
        for (int index = 0; index < stages.Length; index++)
        {
            if (HasReparsePoint(stages[index]))
            {
                L153FaultDiagnostics.Record(L153FaultCode.L153_TX_ROLLBACK_FAILED);
                continue;
            }
            TryDeleteFile(stages[index]);
        }
        string[] backups = SafeGetFiles(baseDir, "*" + BackupMarker + "*");
        Array.Sort(backups, CompareByLastWriteDesc);
        int restored = 0;
        for (int index = 0; index < backups.Length; index++)
        {
            if (ProcessBackupFile(backups[index]))
            {
                restored++;
            }
        }
        return restored;
    }

    private static void WriteAndVerifyStage(
        string stagePath, byte[] payload, byte[] expectedDigest, Func<byte[], bool> validator)
    {
        try
        {
            using (FileStream stream = new FileStream(
                stagePath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(payload, 0, payload.Length);
                stream.Flush(true);
            }
        }
        catch (IOException error)
        {
            if (IsDiskFull(error))
            {
                L153FaultDiagnostics.Record(L153FaultCode.L153_TX_DISK_FULL);
            }
            TryDeleteFile(stagePath);
            throw;
        }
        VerifyStageFile(stagePath, expectedDigest, validator);
    }

    private static void VerifyStageFile(
        string stagePath, byte[] expectedDigest, Func<byte[], bool> validator)
    {
        byte[] stageBytes = ReadAllBytesReadOnly(stagePath);
        if (!BytesEqual(ComputeSha256(stageBytes), expectedDigest))
        {
            TryDeleteFile(stagePath);
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_STAGE_HASH_MISMATCH);
            throw new IOException("L153 stage hash verification failed.");
        }
        if (validator != null && !InvokeValidator(validator, stageBytes))
        {
            TryDeleteFile(stagePath);
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_STAGE_XML_INVALID);
            throw new IOException("L153 stage content validation failed.");
        }
    }

    private static byte[] ReadAllBytesReadOnly(string path)
    {
        using (FileStream stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read))
        using (MemoryStream copy = new MemoryStream())
        {
            stream.CopyTo(copy);
            return copy.ToArray();
        }
    }

    private static void ReplaceWithBackoff(
        string stagePath, string targetPath, string backupPath,
        Action<string, string, string> replaceOverride)
    {
        for (int attempt = 0; attempt <= RetryBackoffMs.Length; attempt++)
        {
            try
            {
                ExecuteReplace(stagePath, targetPath, backupPath, replaceOverride);
                return;
            }
            catch (IOException error)
            {
                if (attempt < RetryBackoffMs.Length && IsRetryableLockError(error))
                {
                    Thread.Sleep(RetryBackoffMs[attempt]);
                    continue;
                }
                RecordReplaceFailure(error);
                RollbackAndCleanup(stagePath, targetPath, backupPath);
                throw;
            }
            catch (UnauthorizedAccessException)
            {
                if (attempt < RetryBackoffMs.Length)
                {
                    Thread.Sleep(RetryBackoffMs[attempt]);
                    continue;
                }
                L153FaultDiagnostics.Record(L153FaultCode.L153_TX_AV_LOCK_TIMEOUT);
                RollbackAndCleanup(stagePath, targetPath, backupPath);
                throw;
            }
        }
    }

    private static void ExecuteReplace(
        string stagePath, string targetPath, string backupPath,
        Action<string, string, string> replaceOverride)
    {
        if (replaceOverride != null)
        {
            replaceOverride(stagePath, targetPath, backupPath);
            return;
        }
        if (File.Exists(targetPath))
        {
            File.Replace(stagePath, targetPath, backupPath, true);
            return;
        }
        File.Move(stagePath, targetPath);
    }

    private static void FinalizeOrRollback(
        string stagePath, string targetPath, string backupPath, Action<string> postCommitVerify)
    {
        if (postCommitVerify != null)
        {
            try
            {
                postCommitVerify(targetPath);
            }
            catch (Exception)
            {
                RollbackAndCleanup(stagePath, targetPath, backupPath);
                throw;
            }
        }
        TryDeleteFile(backupPath);
    }

    private static void RollbackAndCleanup(string stagePath, string targetPath, string backupPath)
    {
        bool stageCleaned = TryDeleteFile(stagePath);
        if (!File.Exists(backupPath))
        {
            L153FaultDiagnostics.Record(
                stageCleaned ? L153FaultCode.L153_TX_ROLLBACK_OK : L153FaultCode.L153_TX_ROLLBACK_FAILED);
            return;
        }
        bool restored = TryRestoreBackup(backupPath, targetPath);
        L153FaultDiagnostics.Record(
            (restored && stageCleaned) ? L153FaultCode.L153_TX_ROLLBACK_OK : L153FaultCode.L153_TX_ROLLBACK_FAILED);
    }

    private static bool ProcessBackupFile(string backupPath)
    {
        int markerIndex = backupPath.LastIndexOf(BackupMarker, StringComparison.OrdinalIgnoreCase);
        if (markerIndex <= 0)
        {
            return false;
        }
        string targetPath = backupPath.Substring(0, markerIndex);
        if (HasReparsePoint(backupPath) || HasReparsePoint(targetPath))
        {
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_ROLLBACK_FAILED);
            return false;
        }
        if (!NeedsRestore(targetPath))
        {
            TryDeleteFile(backupPath);
            return false;
        }
        if (IsXmlPath(targetPath) && !IsValidXmlFile(backupPath))
        {
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_ROLLBACK_FAILED);
            return false;
        }
        bool ok = TryRestoreBackup(backupPath, targetPath);
        L153FaultDiagnostics.Record(ok ? L153FaultCode.L153_TX_ROLLBACK_OK : L153FaultCode.L153_TX_ROLLBACK_FAILED);
        return ok;
    }

    private static bool NeedsRestore(string targetPath)
    {
        if (!File.Exists(targetPath) || TryFs(() => new FileInfo(targetPath).Length == 0L))
        {
            return true;
        }
        if (IsXmlPath(targetPath))
        {
            return !IsValidXmlFile(targetPath);
        }
        return false;
    }

    private static bool IsXmlPath(string path)
    {
        return !string.IsNullOrEmpty(path) && path.EndsWith(".xml", StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsValidXmlFile(string path)
    {
        return TryFs(() => ValidateXmlBytes(ReadAllBytesReadOnly(path)));
    }

    private static bool TryRestoreBackup(string backupPath, string targetPath)
    {
        try
        {
            if (File.Exists(targetPath))
            {
                if (RestoreReplaceOverride != null)
                {
                    RestoreReplaceOverride(backupPath, targetPath);
                }
                else
                {
                    File.Replace(backupPath, targetPath, null, true);
                }
            }
            else
            {
                File.Move(backupPath, targetPath);
            }
            return true;
        }
        catch (PlatformNotSupportedException)
        {
            return TryCopyVerifiedRestore(backupPath, targetPath);
        }
        catch (IOException)
        {
            return false;
        }
        catch (UnauthorizedAccessException)
        {
            return false;
        }
    }

    private static bool TryCopyVerifiedRestore(string backupPath, string targetPath)
    {
        return TryFs(() =>
        {
            byte[] expectedDigest = ComputeSha256(ReadAllBytesReadOnly(backupPath));
            File.Copy(backupPath, targetPath, true);
            byte[] actualDigest = ComputeSha256(ReadAllBytesReadOnly(targetPath));
            if (!BytesEqual(expectedDigest, actualDigest))
            {
                return false;
            }
            return TryDeleteFile(backupPath);
        });
    }

    private static bool TryDeleteFile(string path)
    {
        if (string.IsNullOrEmpty(path) || !File.Exists(path))
        {
            return true;
        }
        return TryFsAction(() => File.Delete(path));
    }

    private static string[] SafeGetFiles(string directory, string pattern)
    {
        string[] found = new string[0];
        TryFsAction(() =>
        {
            found = Directory.GetFiles(directory, pattern, SearchOption.TopDirectoryOnly);
        });
        return found;
    }

    private static bool TryFsAction(Action operation)
    {
        try
        {
            operation();
            return true;
        }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (PlatformNotSupportedException) { return false; }
    }

    private static bool TryFs(Func<bool> operation)
    {
        try { return operation(); }
        catch (IOException) { return false; }
        catch (UnauthorizedAccessException) { return false; }
        catch (PlatformNotSupportedException) { return false; }
    }

    private static void RecordReplaceFailure(IOException error)
    {
        if (IsDiskFull(error))
        {
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_DISK_FULL);
            return;
        }
        if (IsRetryableLockError(error))
        {
            L153FaultDiagnostics.Record(L153FaultCode.L153_TX_AV_LOCK_TIMEOUT);
        }
    }

    private static bool IsDiskFull(IOException error)
    {
        int hr = Marshal.GetHRForException(error);
        return hr == HResultDiskFull || hr == HResultHandleDiskFull;
    }

    private static bool IsRetryableLockError(IOException error)
    {
        int hr = Marshal.GetHRForException(error);
        return hr == HResultSharingViolation || hr == HResultLockViolation || hr == HResultAccessDenied;
    }

    private static bool InvokeValidator(Func<byte[], bool> validator, byte[] data)
    {
        try { return validator(data); }
        catch (XmlException) { return false; }
    }

    private static bool BytesEqual(byte[] left, byte[] right)
    {
        if (left == null || right == null || left.Length != right.Length)
        {
            return false;
        }
        int diff = 0;
        for (int index = 0; index < left.Length; index++)
        {
            diff |= left[index] ^ right[index];
        }
        return diff == 0;
    }

    private static int CompareByLastWriteDesc(string left, string right)
    {
        return File.GetLastWriteTimeUtc(right).CompareTo(File.GetLastWriteTimeUtc(left));
    }
}
}
