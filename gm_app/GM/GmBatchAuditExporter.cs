// 【模块职责】统一收敛 GM 单行命令/安全路径防卫、11 条指令强类型 Schema 校验、SHA-256 链式审计快照与批量预演报告导出。
// 【上下游】消费 GmBookmarks.cs 的 GmBatchDryRunReport 及批量指令输入，输出结构化校验结果、确定性 JSON 与原子落盘审计文件。
// 【线程模型与不变量】无共享可变静态状态，纯函数计算与同目录唯一 .tmp 原子落盘可安全并发调用；严禁网络副作用或写入明文凭据。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持 C# 5 / .NET 4.0+ 零外部依赖与 /warnaserror；改动后须联合编译并全绿通过全部 L152_* 单测。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text;

namespace Kritika
{
internal sealed class GmAuditEntryInput
{
    public string Action { get; set; }
    public string TargetScope { get; set; }
    public bool Valid { get; set; }
    public bool Conflict { get; set; }
    public IDictionary<string, string> Parameters { get; set; }
}

internal sealed class GmAuditEntry
{
    public int Seq { get; set; }
    public string Action { get; set; }
    public string TargetScope { get; set; }
    public bool Valid { get; set; }
    public bool Conflict { get; set; }
    public Dictionary<string, string> Params { get; set; }
    public string ParamsSha256 { get; set; }
    public string PrevSha256 { get; set; }
    public string EntrySha256 { get; set; }
}

internal sealed class GmAuditSnapshot
{
    public string SchemaVersion { get; set; }
    public string BatchId { get; set; }
    public string ExportedUtc { get; set; }
    public string OperatorId { get; set; }
    public string OperatorRole { get; set; }
    public bool DryRun { get; set; }
    public bool CanCommit { get; set; }
    public string GenesisSha256 { get; set; }
    public List<GmAuditEntry> Entries { get; set; }
    public string HeadSha256 { get; set; }
}

internal sealed class GmAuditVerificationResult
{
    public bool IsValid { get; private set; }
    public int MismatchEntryIndex { get; private set; }
    public string MismatchField { get; private set; }
    public string Reason { get; private set; }

    private GmAuditVerificationResult(bool isValid, int entryIndex, string field, string reason)
    {
        IsValid = isValid;
        MismatchEntryIndex = entryIndex;
        MismatchField = field ?? string.Empty;
        Reason = reason ?? string.Empty;
    }

    internal static GmAuditVerificationResult Pass()
    {
        return new GmAuditVerificationResult(true, -1, string.Empty, string.Empty);
    }

    internal static GmAuditVerificationResult Fail(int entryIndex, string field, string reason)
    {
        return new GmAuditVerificationResult(false, entryIndex, field, reason);
    }
}

internal sealed class GmCommandValidationResult
{
    public readonly bool IsValid;
    public readonly string CommandId, OperatorRole, ErrorCode, FieldName, ErrorMessage, NormalizedForm;

    private GmCommandValidationResult(bool isValid, string cmd, string role, string code, string field, string msg, string form)
    {
        IsValid = isValid;
        CommandId = cmd ?? string.Empty;
        OperatorRole = role ?? string.Empty;
        ErrorCode = code ?? string.Empty;
        FieldName = field ?? string.Empty;
        ErrorMessage = msg ?? string.Empty;
        NormalizedForm = form ?? string.Empty;
    }

    internal static GmCommandValidationResult Pass(string cmd, string role, string form)
    {
        return new GmCommandValidationResult(true, cmd, role, string.Empty, string.Empty, string.Empty, form);
    }

    internal static GmCommandValidationResult Fail(string cmd, string role, string code, string field, string msg)
    {
        return new GmCommandValidationResult(false, cmd, role, code, field, msg, string.Empty);
    }
}

internal sealed class GmBatchCommandRequest
{
    public readonly string CommandId;
    public readonly IDictionary<string, string> Parameters;

    internal GmBatchCommandRequest(string commandId, IDictionary<string, string> parameters)
    {
        CommandId = commandId;
        Parameters = parameters;
    }
}

internal sealed class GmBatchPreviewReport
{
    public readonly string OperatorRole;
    public readonly int TotalCount, AcceptedCount, RejectedCount;
    public readonly IList<GmCommandValidationResult> Results;
    public bool AllPassed { get { return RejectedCount == 0; } }

    internal GmBatchPreviewReport(string role, List<GmCommandValidationResult> results, int accepted, int rejected)
    {
        OperatorRole = role ?? string.Empty;
        Results = results.AsReadOnly();
        TotalCount = results.Count;
        AcceptedCount = accepted;
        RejectedCount = rejected;
    }
}

internal static class GmBatchAuditExporter
{
    internal const int MaxCommandLength = 24500;
    internal const string SchemaVersion = "1.0";
    internal const string UtcFormat = "yyyy-MM-dd'T'HH:mm:ss.fff'Z'";
    internal const string GenesisSha256 =
        "0000000000000000000000000000000000000000000000000000000000000000";

    internal const string RoleSuperAdmin = "SUPER_ADMIN";
    internal const string RoleGmOperator = "GM_OPERATOR";
    internal const long MinLevel = 1L, MaxLevel = 70L, MinItemQuantity = 1L, MaxItemQuantity = 99L;
    internal const long MaxCurrency = 999999999999L, MaxVipStep = 20L;
    internal const decimal MinRate = 0.1m, MaxRate = 10.0m;
    internal const long MaxMuteMinutes = 43200L, MaxMuteSeconds = 2592000L;
    internal const long MaxBanMinutes = 525600L, MaxBanSeconds = 31536000L;
    internal const int MaxSnapshotIdLength = 64, MaxTitleLength = 80, MaxReasonLength = 200;
    internal const int MaxBroadcastLength = 300, MaxBodyLength = 500;

    private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
    private static readonly char[] PathSeparators = new char[] { '\\', '/' };
    private static readonly HashSet<string> ReservedDeviceNames = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
    };

    private static readonly string[] SensitiveKeyMarkers =
    {
        "password", "passwd", "pwd", "token", "secret",
        "credential", "apikey", "api_key", "private_key", "auth_header", "cookie"
    };

    private static readonly HashSet<string> SuperAdminOnly = SetOf("backup", "rollback");
    private static readonly HashSet<string> AllowedRateKeys = SetOf(
        "experience", "gold", "drop", "enhance", "raid", "water", "fishing",
        "fatigue", "enforce", "observe", "correct", "quarantine", "suspend");

    private static readonly Dictionary<string, HashSet<string>> AllowedFields =
        new Dictionary<string, HashSet<string>>(StringComparer.Ordinal)
    {
        { "edit_character", SetOf("character_id", "id", "level", "gold", "cash_point", "vip_step", "reason") },
        { "send_mail", SetOf("character_id", "owner", "item_id", "item", "quantity", "qty", "gold", "cash_point", "title", "body", "message", "reason") },
        { "recall_mail", SetOf("mail_id", "reason") },
        { "rates", SetOf("exp_rate", "gold_rate", "drop_rate", "key", "value", "reason") },
        { "kick", SetOf("account_id", "character_id", "target_type", "target_value", "reason") },
        { "mute", SetOf("account_id", "character_id", "id", "duration_minutes", "seconds", "reason") },
        { "ban", SetOf("account_id", "character_id", "target_type", "target_value", "duration_minutes", "duration", "reason") },
        { "unban", SetOf("ban_id", "account_id", "character_id", "reason") },
        { "broadcast", SetOf("message", "reason") },
        { "backup", SetOf("snapshot_id", "label", "reason") },
        { "rollback", SetOf("snapshot_id", "token", "reason") }
    };

    // --- 1. Single-line command sanitizer, safe local path guard, null-safe JSON readers ---

    internal static bool ValidateSingleLineCommand(string command, out string error)
    {
        error = string.Empty;
        if (string.IsNullOrEmpty(command))
        {
            error = "命令不能为空。";
            return false;
        }
        if (command.Length > MaxCommandLength)
        {
            error = "命令长度超出单行上限。";
            return false;
        }
        string controlError = FindCommandControlError(command);
        if (controlError.Length > 0)
        {
            error = controlError;
            return false;
        }
        if (command.Trim().Length == 0)
        {
            error = "命令不能仅包含空白字符。";
            return false;
        }
        return true;
    }

    internal static bool TryGetNonEmptyParentDirectory(string path, out string parentDir)
    {
        parentDir = string.Empty;
        if (string.IsNullOrWhiteSpace(path) || HasControlChar(path) || IsUncPrefix(path) || HasTraversalSegment(path))
        {
            return false;
        }
        int lastSep = path.LastIndexOfAny(PathSeparators);
        if (lastSep < 0)
        {
            return false;
        }
        if (IsRootOnlyPath(path))
        {
            return false;
        }
        string candidate = ExtractParentSlice(path, lastSep);
        if (string.IsNullOrWhiteSpace(candidate))
        {
            return false;
        }
        parentDir = candidate;
        return true;
    }

    internal static bool ValidateSafeLocalPath(string path, string baseDirectory, out string error)
    {
        error = string.Empty;
        string normalizedPath;
        bool pathIsDrive;
        bool pathIsRooted;
        if (!TryValidateAndNormalizePath(path, out normalizedPath, out pathIsDrive, out pathIsRooted, out error))
        {
            return false;
        }
        if (string.IsNullOrWhiteSpace(baseDirectory))
        {
            return ValidateStandalonePath(path, pathIsRooted, out error);
        }
        return ValidatePathAgainstBase(normalizedPath, pathIsDrive, pathIsRooted, baseDirectory, out error);
    }

    internal static bool TryGetRequiredString(IDictionary<string, object> dict, string key, out string value)
    {
        value = string.Empty;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        object raw;
        if (!dict.TryGetValue(key, out raw) || raw == null)
        {
            return false;
        }
        string text = raw as string;
        if (string.IsNullOrWhiteSpace(text))
        {
            return false;
        }
        value = text;
        return true;
    }

    internal static bool TryGetRequiredString(IDictionary<string, string> dict, string key, out string value)
    {
        value = string.Empty;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        string text;
        if (!dict.TryGetValue(key, out text) || string.IsNullOrWhiteSpace(text))
        {
            return false;
        }
        value = text;
        return true;
    }

    internal static bool TryGetRequiredBool(IDictionary<string, object> dict, string key, out bool value)
    {
        value = false;
        if (dict == null || string.IsNullOrEmpty(key))
        {
            return false;
        }
        object raw;
        if (!dict.TryGetValue(key, out raw) || !(raw is bool))
        {
            return false;
        }
        value = (bool)raw;
        return true;
    }

    private static string FindCommandControlError(string command)
    {
        for (int i = 0; i < command.Length; i++)
        {
            char ch = command[i];
            if (ch == '\r' || ch == '\n' || ch == '\u0085' || ch == '\u2028' || ch == '\u2029')
            {
                return "命令仅支持单行输入，禁止包含换行符。";
            }
            if (ch == '\0')
            {
                return "命令禁止包含空字符 (NUL)。";
            }
            if (ch < 0x20 || ch == 0x7F)
            {
                return "命令禁止包含 ASCII 控制字符。";
            }
        }
        return string.Empty;
    }

    private static bool ValidateStandalonePath(string rawPath, bool pathIsRooted, out string error)
    {
        error = string.Empty;
        if (!pathIsRooted)
        {
            error = "路径必须为本机绝对路径。";
            return false;
        }
        string parentDir;
        if (!TryGetNonEmptyParentDirectory(rawPath, out parentDir))
        {
            error = "路径缺少有效的非空父目录。";
            return false;
        }
        return true;
    }

    private static bool ValidatePathAgainstBase(
        string normalizedPath, bool pathIsDrive, bool pathIsRooted, string baseDirectory, out string error)
    {
        string normalizedBase;
        bool baseIsDrive;
        bool baseIsRooted;
        if (!TryValidateAndNormalizePath(baseDirectory, out normalizedBase, out baseIsDrive, out baseIsRooted, out error))
        {
            error = "基目录无效：" + error;
            return false;
        }
        if (!baseIsRooted)
        {
            error = "基目录必须为本机绝对路径。";
            return false;
        }
        string effective = ResolveEffectivePath(normalizedPath, pathIsDrive, pathIsRooted, normalizedBase, baseIsDrive);
        if (effective.Length == 0)
        {
            error = "路径与基目录根类型不一致。";
            return false;
        }
        if (!IsWithinBase(effective, normalizedBase, baseIsDrive))
        {
            error = "路径超出允许的基目录范围。";
            return false;
        }
        string parentDir;
        if (!TryGetNonEmptyParentDirectory(effective, out parentDir))
        {
            error = "路径缺少有效的非空父目录。";
            return false;
        }
        return true;
    }

    private static string ResolveEffectivePath(
        string normalizedPath, bool pathIsDrive, bool pathIsRooted, string normalizedBase, bool baseIsDrive)
    {
        if (!pathIsRooted)
        {
            return normalizedBase.EndsWith("/", StringComparison.Ordinal)
                ? normalizedBase + normalizedPath
                : normalizedBase + "/" + normalizedPath;
        }
        if (pathIsDrive != baseIsDrive)
        {
            return string.Empty;
        }
        return normalizedPath;
    }

    private static bool IsWithinBase(string candidate, string normalizedBase, bool caseInsensitive)
    {
        StringComparison cmp = caseInsensitive ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (string.Equals(candidate, normalizedBase, cmp))
        {
            return true;
        }
        string prefix = normalizedBase.EndsWith("/", StringComparison.Ordinal)
            ? normalizedBase
            : normalizedBase + "/";
        return candidate.StartsWith(prefix, cmp);
    }

    private static bool TryValidateAndNormalizePath(
        string path, out string normalized, out bool isDrive, out bool isRooted, out string error)
    {
        normalized = string.Empty;
        isDrive = false;
        isRooted = false;
        error = string.Empty;
        if (string.IsNullOrWhiteSpace(path))
        {
            error = "路径不能为空。";
            return false;
        }
        if (HasControlChar(path))
        {
            error = "路径禁止包含控制字符。";
            return false;
        }
        if (IsUncPrefix(path))
        {
            error = "禁止使用 UNC 网络共享或设备前缀路径。";
            return false;
        }
        return NormalizeSegments(path, out normalized, out isDrive, out isRooted, out error);
    }

    private static bool NormalizeSegments(
        string path, out string normalized, out bool isDrive, out bool isRooted, out string error)
    {
        normalized = string.Empty;
        isDrive = IsWindowsDriveRooted(path);
        isRooted = isDrive || path[0] == '/' || path[0] == '\\';
        error = string.Empty;
        string root = ExtractRootPrefix(path, isDrive, isRooted);
        string body = root.Length > 0 ? path.Substring(root.Length) : path;
        var clean = new List<string>();
        if (!CollectCleanSegments(body, clean, out error))
        {
            return false;
        }
        normalized = root + string.Join("/", clean.ToArray());
        return true;
    }

    private static bool CollectCleanSegments(string body, List<string> clean, out string error)
    {
        error = string.Empty;
        string[] parts = body.Split(PathSeparators, StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i < parts.Length; i++)
        {
            string segment = parts[i];
            if (segment == ".")
            {
                continue;
            }
            if (segment == "..")
            {
                error = "路径禁止包含上级目录穿越段 (..)。";
                return false;
            }
            if (!ValidateSegmentName(segment, out error))
            {
                return false;
            }
            clean.Add(segment);
        }
        return true;
    }

    private static bool ValidateSegmentName(string segment, out string error)
    {
        error = string.Empty;
        if (segment.IndexOf(':') >= 0)
        {
            error = "路径段禁止包含驱动器相对路径或备用数据流冒号。";
            return false;
        }
        int dot = segment.IndexOf('.');
        string baseName = dot >= 0 ? segment.Substring(0, dot) : segment;
        baseName = baseName.TrimEnd(' ');
        if (ReservedDeviceNames.Contains(baseName))
        {
            error = "路径禁止包含 Windows 保留设备名。";
            return false;
        }
        return true;
    }

    private static bool HasControlChar(string value)
    {
        for (int i = 0; i < value.Length; i++)
        {
            char ch = value[i];
            if (ch < 0x20 || ch == 0x7F)
            {
                return true;
            }
        }
        return false;
    }

    private static bool IsUncPrefix(string path)
    {
        return path.StartsWith(@"\\", StringComparison.Ordinal) || path.StartsWith("//", StringComparison.Ordinal);
    }

    private static bool HasTraversalSegment(string path)
    {
        string[] parts = path.Split(PathSeparators, StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i < parts.Length; i++)
        {
            if (parts[i] == "..")
            {
                return true;
            }
        }
        return false;
    }

    private static bool IsWindowsDriveRooted(string path)
    {
        if (path.Length < 3 || path[1] != ':')
        {
            return false;
        }
        char drive = path[0];
        bool asciiLetter = (drive >= 'A' && drive <= 'Z') || (drive >= 'a' && drive <= 'z');
        return asciiLetter && (path[2] == '\\' || path[2] == '/');
    }

    private static bool IsRootOnlyPath(string path)
    {
        if (IsWindowsDriveRooted(path))
        {
            return path.Substring(2).Trim(PathSeparators).Length == 0;
        }
        return path.Trim(PathSeparators).Length == 0;
    }

    private static string ExtractParentSlice(string path, int lastSep)
    {
        if (lastSep == 0)
        {
            return path.Substring(0, 1);
        }
        if (IsWindowsDriveRooted(path) && lastSep == 2)
        {
            return path.Substring(0, 3);
        }
        return path.Substring(0, lastSep);
    }

    private static string ExtractRootPrefix(string path, bool isDrive, bool isRooted)
    {
        if (isDrive)
        {
            return char.ToUpperInvariant(path[0]) + ":/";
        }
        if (isRooted)
        {
            return "/";
        }
        return string.Empty;
    }

    // --- 2. SHA-256 audit snapshot chain creation, verification, serialization & atomic export ---

    internal static GmAuditSnapshot CreateSnapshot(
        string batchId, DateTime exportedUtc, string operatorId, string operatorRole,
        bool dryRun, bool canCommit, IList<GmAuditEntryInput> inputs)
    {
        RequireNonEmpty(batchId, "batchId");
        RequireNonEmpty(operatorId, "operatorId");
        RequireNonEmpty(operatorRole, "operatorRole");
        if (inputs == null) { throw new ArgumentNullException("inputs"); }
        DateTime utc = exportedUtc.Kind == DateTimeKind.Utc ? exportedUtc : exportedUtc.ToUniversalTime();
        string utcText = utc.ToString(UtcFormat, CultureInfo.InvariantCulture);
        var entries = new List<GmAuditEntry>(inputs.Count);
        string prevHash = GenesisSha256;
        for (int i = 0; i < inputs.Count; i++)
        {
            GmAuditEntry entry = BuildEntry(i + 1, utcText, operatorId, prevHash, inputs[i]);
            entries.Add(entry);
            prevHash = entry.EntrySha256;
        }
        return new GmAuditSnapshot
        {
            SchemaVersion = SchemaVersion, BatchId = batchId, ExportedUtc = utcText,
            OperatorId = operatorId, OperatorRole = operatorRole, DryRun = dryRun,
            CanCommit = canCommit, GenesisSha256 = GenesisSha256, Entries = entries, HeadSha256 = prevHash
        };
    }

    internal static string ComputeParamsSha256(IDictionary<string, string> parameters)
    {
        var sb = new StringBuilder();
        AppendCanonicalParamsJson(sb, parameters);
        return ComputeUtf8Sha256Hex(sb.ToString());
    }

    internal static string ComputeEntrySha256(
        int seq, string exportedUtc, string operatorId, string action,
        string targetScope, string paramsSha256, string prevSha256)
    {
        string payload = string.Format(
            CultureInfo.InvariantCulture, "{0}|{1}|{2}|{3}|{4}|{5}|{6}",
            seq, exportedUtc ?? string.Empty, operatorId ?? string.Empty,
            action ?? string.Empty, targetScope ?? string.Empty,
            paramsSha256 ?? string.Empty, prevSha256 ?? string.Empty);
        return ComputeUtf8Sha256Hex(payload);
    }

    internal static GmAuditVerificationResult VerifyAuditChain(GmAuditSnapshot snapshot)
    {
        GmAuditVerificationResult headerError = VerifySnapshotHeader(snapshot);
        if (headerError != null) { return headerError; }
        string expectedPrev = snapshot.GenesisSha256;
        for (int i = 0; i < snapshot.Entries.Count; i++)
        {
            GmAuditEntry entry = snapshot.Entries[i];
            GmAuditVerificationResult entryError = VerifySingleEntry(snapshot, entry, i, expectedPrev);
            if (entryError != null) { return entryError; }
            expectedPrev = entry.EntrySha256;
        }
        if (!string.Equals(snapshot.HeadSha256, expectedPrev, StringComparison.Ordinal))
        {
            return GmAuditVerificationResult.Fail(-1, "head_sha256", "head_sha256 mismatch");
        }
        return GmAuditVerificationResult.Pass();
    }

    internal static string SerializeSnapshot(GmAuditSnapshot snapshot)
    {
        if (snapshot == null) { throw new ArgumentNullException("snapshot"); }
        var sb = new StringBuilder(512).Append('{');
        AppendField(sb, "schema_version", snapshot.SchemaVersion, false, true);
        AppendField(sb, "batch_id", snapshot.BatchId, true, true);
        AppendField(sb, "exported_utc", snapshot.ExportedUtc, true, true);
        AppendField(sb, "operator_id", snapshot.OperatorId, true, true);
        AppendField(sb, "operator_role", snapshot.OperatorRole, true, true);
        AppendField(sb, "dry_run", snapshot.DryRun ? "true" : "false", true, false);
        AppendField(sb, "can_commit", snapshot.CanCommit ? "true" : "false", true, false);
        AppendField(sb, "genesis_sha256", snapshot.GenesisSha256, true, true);
        sb.Append(",\"entries\":[");
        if (snapshot.Entries != null)
        {
            for (int i = 0; i < snapshot.Entries.Count; i++)
            {
                if (i > 0) { sb.Append(','); }
                AppendEntryJson(sb, snapshot.Entries[i]);
            }
        }
        sb.Append(']');
        AppendField(sb, "head_sha256", snapshot.HeadSha256, true, true);
        return sb.Append('}').ToString();
    }

    internal static string ValidateExportPath(string baseDir, string targetPath)
    {
        RequireNonEmpty(baseDir, "baseDir");
        RequireNonEmpty(targetPath, "targetPath");
        RejectControlCharacters(baseDir, "baseDir");
        RejectControlCharacters(targetPath, "targetPath");
        RejectUncOrTraversalOrReserved(targetPath);

        string fullBase = Path.GetFullPath(baseDir);
        string sep = Path.DirectorySeparatorChar.ToString();
        string trimmedBase = fullBase.TrimEnd(PathSeparators);
        string basePrefix = trimmedBase.Length == 0 ? sep : trimmedBase + sep;

        string normalized = targetPath.Replace('\\', Path.DirectorySeparatorChar)
            .Replace('/', Path.DirectorySeparatorChar);
        string candidate = Path.IsPathRooted(normalized) ? normalized : Path.Combine(fullBase, normalized);
        string fullTarget = Path.GetFullPath(candidate);

        StringComparison cmp = Path.DirectorySeparatorChar == '\\'
            ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;
        if (!fullTarget.StartsWith(basePrefix, cmp) || fullTarget.Length <= basePrefix.Length)
        {
            throw new ArgumentException("Target export path escapes allowed base directory.", "targetPath");
        }
        if (string.IsNullOrEmpty(Path.GetFileName(fullTarget)))
        {
            throw new ArgumentException("Target export path must reference a file.", "targetPath");
        }
        return fullTarget;
    }

    internal static string ExportSnapshotToFile(GmAuditSnapshot snapshot, string baseDir, string targetPath)
    {
        GmAuditVerificationResult check = VerifyAuditChain(snapshot);
        if (!check.IsValid) { throw new InvalidOperationException("Invalid audit chain: " + check.Reason); }
        string fullTarget = ValidateExportPath(baseDir, targetPath);
        WriteBytesAtomically(fullTarget, Utf8NoBom.GetBytes(SerializeSnapshot(snapshot)));
        return fullTarget;
    }

    private static GmAuditEntry BuildEntry(
        int seq, string utcText, string operatorId, string prevHash, GmAuditEntryInput input)
    {
        if (input == null) { throw new ArgumentException("Audit entry input must not be null.", "inputs"); }
        RequireNonEmpty(input.Action, "Action");
        RequireNonEmpty(input.TargetScope, "TargetScope");
        var copiedParams = CopyAndValidateParams(input.Parameters);
        string paramsHash = ComputeParamsSha256(copiedParams);
        string entryHash = ComputeEntrySha256(
            seq, utcText, operatorId, input.Action, input.TargetScope, paramsHash, prevHash);
        return new GmAuditEntry
        {
            Seq = seq, Action = input.Action, TargetScope = input.TargetScope,
            Valid = input.Valid, Conflict = input.Conflict, Params = copiedParams,
            ParamsSha256 = paramsHash, PrevSha256 = prevHash, EntrySha256 = entryHash
        };
    }

    private static Dictionary<string, string> CopyAndValidateParams(IDictionary<string, string> source)
    {
        var copy = new Dictionary<string, string>(StringComparer.Ordinal);
        if (source == null) { return copy; }
        var keys = new List<string>(source.Keys);
        keys.Sort(StringComparer.Ordinal);
        for (int i = 0; i < keys.Count; i++)
        {
            string key = keys[i];
            if (string.IsNullOrEmpty(key)) { throw new ArgumentException("Parameter key must not be empty."); }
            RejectSensitiveKey(key);
            copy[key] = source[key];
        }
        return copy;
    }

    private static void RejectSensitiveKey(string key)
    {
        string lower = key.ToLowerInvariant();
        for (int i = 0; i < SensitiveKeyMarkers.Length; i++)
        {
            if (lower.IndexOf(SensitiveKeyMarkers[i], StringComparison.Ordinal) >= 0)
            {
                throw new ArgumentException("Sensitive credential parameter key is not allowed: " + key);
            }
        }
    }

    private static GmAuditVerificationResult VerifySnapshotHeader(GmAuditSnapshot snapshot)
    {
        if (snapshot == null) { return GmAuditVerificationResult.Fail(-1, "snapshot", "snapshot is null"); }
        if (string.IsNullOrWhiteSpace(snapshot.SchemaVersion))
        { return GmAuditVerificationResult.Fail(-1, "schema_version", "schema_version is missing"); }
        if (string.IsNullOrWhiteSpace(snapshot.BatchId))
        { return GmAuditVerificationResult.Fail(-1, "batch_id", "batch_id is missing"); }
        if (string.IsNullOrWhiteSpace(snapshot.OperatorId))
        { return GmAuditVerificationResult.Fail(-1, "operator_id", "operator_id is missing"); }
        if (string.IsNullOrWhiteSpace(snapshot.OperatorRole))
        { return GmAuditVerificationResult.Fail(-1, "operator_role", "operator_role is missing"); }
        if (!IsStrictUtcTimestamp(snapshot.ExportedUtc))
        { return GmAuditVerificationResult.Fail(-1, "exported_utc", "invalid UTC format"); }
        if (!string.Equals(snapshot.GenesisSha256, GenesisSha256, StringComparison.Ordinal))
        { return GmAuditVerificationResult.Fail(-1, "genesis_sha256", "invalid genesis_sha256"); }
        if (snapshot.Entries == null) { return GmAuditVerificationResult.Fail(-1, "entries", "entries is null"); }
        return null;
    }

    private static GmAuditVerificationResult VerifySingleEntry(
        GmAuditSnapshot snapshot, GmAuditEntry entry, int index, string expectedPrev)
    {
        if (entry == null) { return GmAuditVerificationResult.Fail(index, "entry", "entry is null"); }
        if (entry.Seq != index + 1)
        { return GmAuditVerificationResult.Fail(index, "seq", "entry sequence is not contiguous"); }
        if (!string.Equals(entry.PrevSha256, expectedPrev, StringComparison.Ordinal))
        { return GmAuditVerificationResult.Fail(index, "prev_sha256", "prev_sha256 mismatch"); }
        if (!string.Equals(entry.ParamsSha256, ComputeParamsSha256(entry.Params), StringComparison.Ordinal))
        { return GmAuditVerificationResult.Fail(index, "params_sha256", "params_sha256 mismatch"); }
        string computed = ComputeEntrySha256(
            entry.Seq, snapshot.ExportedUtc, snapshot.OperatorId,
            entry.Action, entry.TargetScope, entry.ParamsSha256, entry.PrevSha256);
        if (!string.Equals(entry.EntrySha256, computed, StringComparison.Ordinal))
        { return GmAuditVerificationResult.Fail(index, "entry_sha256", "entry_sha256 mismatch"); }
        return null;
    }

    private static bool IsStrictUtcTimestamp(string value)
    {
        if (string.IsNullOrEmpty(value) || value.Length != 24) { return false; }
        DateTime parsed;
        return DateTime.TryParseExact(
            value, UtcFormat, CultureInfo.InvariantCulture,
            DateTimeStyles.AssumeUniversal | DateTimeStyles.AdjustToUniversal, out parsed);
    }

    private static void RejectControlCharacters(string value, string paramName)
    {
        for (int i = 0; i < value.Length; i++)
        {
            if (value[i] < 0x20 || value[i] == 0x7F)
            { throw new ArgumentException("Path contains control or NUL characters.", paramName); }
        }
    }

    private static void RejectUncOrTraversalOrReserved(string targetPath)
    {
        string trimmed = targetPath.TrimStart();
        if (trimmed.StartsWith("\\\\", StringComparison.Ordinal) || trimmed.StartsWith("//", StringComparison.Ordinal))
        { throw new ArgumentException("UNC network paths are rejected.", "targetPath"); }
        string[] segments = targetPath.Split(PathSeparators);
        for (int i = 0; i < segments.Length; i++) { ValidatePathSegment(segments[i], i == 0); }
    }

    private static void ValidatePathSegment(string segment, bool isFirst)
    {
        if (segment.Length == 0) { return; }
        if (string.Equals(segment, "..", StringComparison.Ordinal))
        { throw new ArgumentException("Directory traversal '..' is rejected.", "targetPath"); }
        bool isWinDrive = Path.DirectorySeparatorChar == '\\' && isFirst &&
            segment.Length == 2 && char.IsLetter(segment[0]) && segment[1] == ':';
        if (segment.IndexOf(':') >= 0 && !isWinDrive)
        { throw new ArgumentException("Drive prefix or alternate data stream is rejected.", "targetPath"); }
        string cleaned = segment.TrimEnd(' ', '.');
        int dotIndex = cleaned.IndexOf('.');
        string stem = dotIndex >= 0 ? cleaned.Substring(0, dotIndex) : cleaned;
        if (ReservedDeviceNames.Contains(stem))
        { throw new ArgumentException("Windows reserved device name is rejected: " + segment, "targetPath"); }
    }

    private static void WriteBytesAtomically(string fullTarget, byte[] payload)
    {
        string folder = Path.GetDirectoryName(fullTarget);
        Directory.CreateDirectory(folder);
        string staged = Path.Combine(
            folder, Path.GetFileName(fullTarget) + "." + Guid.NewGuid().ToString("N") + ".tmp");
        try
        {
            using (var stream = new FileStream(staged, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                stream.Write(payload, 0, payload.Length);
                stream.Flush(true);
            }
            if (File.Exists(fullTarget)) { File.Replace(staged, fullTarget, null); }
            else { File.Move(staged, fullTarget); }
        }
        finally
        {
            if (File.Exists(staged)) { File.Delete(staged); }
        }
    }

    private static void AppendEntryJson(StringBuilder sb, GmAuditEntry entry)
    {
        sb.Append('{');
        AppendField(sb, "seq", entry.Seq.ToString(CultureInfo.InvariantCulture), false, false);
        AppendField(sb, "action", entry.Action, true, true);
        AppendField(sb, "target_scope", entry.TargetScope, true, true);
        AppendField(sb, "valid", entry.Valid ? "true" : "false", true, false);
        AppendField(sb, "conflict", entry.Conflict ? "true" : "false", true, false);
        sb.Append(",\"params\":");
        AppendCanonicalParamsJson(sb, entry.Params);
        AppendField(sb, "params_sha256", entry.ParamsSha256, true, true);
        AppendField(sb, "prev_sha256", entry.PrevSha256, true, true);
        AppendField(sb, "entry_sha256", entry.EntrySha256, true, true);
        sb.Append('}');
    }

    private static void AppendCanonicalParamsJson(StringBuilder sb, IDictionary<string, string> parameters)
    {
        sb.Append('{');
        if (parameters != null && parameters.Count > 0)
        {
            var keys = new List<string>(parameters.Keys);
            keys.Sort(StringComparer.Ordinal);
            for (int i = 0; i < keys.Count; i++)
            {
                if (i > 0) { sb.Append(','); }
                AppendJsonString(sb, keys[i]);
                sb.Append(':');
                AppendJsonString(sb, parameters[keys[i]]);
            }
        }
        sb.Append('}');
    }

    private static void AppendField(StringBuilder sb, string name, string value, bool comma, bool quoteValue)
    {
        if (comma) { sb.Append(','); }
        AppendJsonString(sb, name);
        sb.Append(':');
        if (quoteValue) { AppendJsonString(sb, value); }
        else { sb.Append(value); }
    }

    private static void AppendJsonString(StringBuilder sb, string value)
    {
        if (value == null)
        {
            sb.Append("null");
            return;
        }
        sb.Append('"');
        for (int i = 0; i < value.Length; i++) { AppendEscapedChar(sb, value[i]); }
        sb.Append('"');
    }

    private static void AppendEscapedChar(StringBuilder sb, char c)
    {
        string simple = GetSimpleJsonEscape(c);
        if (simple != null) { sb.Append(simple); }
        else if (c < 0x20) { sb.Append("\\u").Append(((int)c).ToString("x4", CultureInfo.InvariantCulture)); }
        else { sb.Append(c); }
    }

    private static string GetSimpleJsonEscape(char c)
    {
        if (c == '"') { return "\\\""; }
        if (c == '\\') { return "\\\\"; }
        if (c == '\b') { return "\\b"; }
        if (c == '\f') { return "\\f"; }
        if (c == '\n') { return "\\n"; }
        if (c == '\r') { return "\\r"; }
        if (c == '\t') { return "\\t"; }
        return null;
    }

    private static string ComputeUtf8Sha256Hex(string text)
    {
        using (SHA256 sha = SHA256.Create())
        {
            byte[] hash = sha.ComputeHash(Utf8NoBom.GetBytes(text));
            var sb = new StringBuilder(hash.Length * 2);
            for (int i = 0; i < hash.Length; i++)
            { sb.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture)); }
            return sb.ToString();
        }
    }

    private static void RequireNonEmpty(string value, string paramName)
    {
        if (string.IsNullOrWhiteSpace(value))
        { throw new ArgumentException("Required value must not be empty.", paramName); }
    }

    // --- 3. 11-command strict schema validator, batch preview & preview audit JSON export ---

    internal static GmCommandValidationResult ValidateCommand(string operatorRole, string commandId,
        IDictionary<string, string> parameters)
    {
        GmCommandValidationResult err = ValidateRoleAndCommand(operatorRole, commandId);
        if (err != null) { return err; }
        IDictionary<string, string> fields = parameters ?? new Dictionary<string, string>(StringComparer.Ordinal);
        err = ValidateFieldHygiene(operatorRole, commandId, fields);
        if (err != null) { return err; }
        err = ValidateCommandSchema(operatorRole, commandId, fields);
        return err ?? GmCommandValidationResult.Pass(commandId, operatorRole, BuildSafeForm(commandId, fields));
    }

    internal static GmBatchPreviewReport PreviewBatch(string operatorRole, IEnumerable<GmBatchCommandRequest> requests)
    {
        var results = new List<GmCommandValidationResult>();
        int accepted = 0, rejected = 0;
        if (requests != null)
        {
            foreach (GmBatchCommandRequest item in requests)
            {
                GmCommandValidationResult res = item == null
                    ? Fail(string.Empty, operatorRole, "NULL_REQUEST", "request", "批次条目为空")
                    : ValidateCommand(operatorRole, item.CommandId, item.Parameters);
                results.Add(res);
                if (res.IsValid) { accepted++; } else { rejected++; }
            }
        }
        return new GmBatchPreviewReport(operatorRole, results, accepted, rejected);
    }

    internal static string ExportAuditJson(GmBatchPreviewReport report)
    {
        if (report == null)
        {
            return "{\"operatorRole\":\"\",\"total\":0,\"accepted\":0,\"rejected\":0,\"allPassed\":true,\"entries\":[]}";
        }
        var sb = new StringBuilder();
        sb.Append("{\"operatorRole\":\"").Append(EscapeJson(report.OperatorRole)).Append("\",\"total\":")
          .Append(report.TotalCount.ToString(CultureInfo.InvariantCulture)).Append(",\"accepted\":")
          .Append(report.AcceptedCount.ToString(CultureInfo.InvariantCulture)).Append(",\"rejected\":")
          .Append(report.RejectedCount.ToString(CultureInfo.InvariantCulture)).Append(",\"allPassed\":")
          .Append(report.AllPassed ? "true" : "false").Append(",\"entries\":[");
        for (int i = 0; i < report.Results.Count; i++)
        {
            if (i > 0) { sb.Append(","); }
            GmCommandValidationResult e = report.Results[i];
            sb.Append("{\"commandId\":\"").Append(EscapeJson(e.CommandId)).Append("\",\"valid\":")
              .Append(e.IsValid ? "true" : "false").Append(",\"errorCode\":\"").Append(EscapeJson(e.ErrorCode))
              .Append("\",\"field\":\"").Append(EscapeJson(e.FieldName)).Append("\",\"message\":\"")
              .Append(EscapeJson(e.ErrorMessage)).Append("\"}");
        }
        return sb.Append("]}").ToString();
    }

    private static GmCommandValidationResult ValidateRoleAndCommand(string role, string cmd)
    {
        if (string.IsNullOrEmpty(role) || HasCtrl(role)) { return Fail(cmd, role, "INVALID_ROLE", "operator_role", "操作者角色缺失或含控制字符"); }
        if (role != RoleGmOperator && role != RoleSuperAdmin) { return Fail(cmd, role, "UNKNOWN_ROLE", "operator_role", "未授权的操作者角色"); }
        if (string.IsNullOrEmpty(cmd) || HasCtrl(cmd) || !AllowedFields.ContainsKey(cmd)) { return Fail(cmd, role, "UNKNOWN_COMMAND", "command_id", "未注册或非法的 GM 指令 ID"); }
        if (SuperAdminOnly.Contains(cmd) && role != RoleSuperAdmin) { return Fail(cmd, role, "FORBIDDEN_ROLE", "operator_role", "该高危指令仅限 SUPER_ADMIN 执行"); }
        return null;
    }

    private static GmCommandValidationResult ValidateFieldHygiene(string role, string cmd, IDictionary<string, string> fields)
    {
        HashSet<string> allowed = AllowedFields[cmd];
        foreach (KeyValuePair<string, string> kv in fields)
        {
            if (string.IsNullOrEmpty(kv.Key) || HasCtrl(kv.Key)) { return Fail(cmd, role, "INVALID_KEY", "key", "参数键为空或包含控制字符"); }
            if (!allowed.Contains(kv.Key)) { return Fail(cmd, role, "UNKNOWN_FIELD", kv.Key, "包含未声明的多余参数键"); }
            if (kv.Value == null || HasCtrl(kv.Value)) { return Fail(cmd, role, "CONTROL_CHAR", kv.Key, "参数值为空或包含 CRLF/NUL/控制字符"); }
        }
        return null;
    }

    private static GmCommandValidationResult ValidateCommandSchema(string r, string c, IDictionary<string, string> f)
    {
        switch (c)
        {
        case "edit_character":
            return FirstError(CheckAliasInt(r, c, f, "character_id", "id", 1L, long.MaxValue, true),
                CheckInt(r, c, f, "level", MinLevel, MaxLevel, false), CheckInt(r, c, f, "gold", 0L, MaxCurrency, false),
                CheckInt(r, c, f, "cash_point", 0L, MaxCurrency, false), CheckInt(r, c, f, "vip_step", 0L, MaxVipStep, false),
                CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "send_mail": return ValidateSendMail(r, c, f);
        case "recall_mail":
            return FirstError(CheckInt(r, c, f, "mail_id", 1L, long.MaxValue, true), CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "rates": return ValidateRates(r, c, f);
        case "kick": return FirstError(ValidateTarget(r, c, f), CheckText(r, c, f, "reason", MaxReasonLength, true));
        case "mute": return ValidateMute(r, c, f);
        case "ban": return ValidateBan(r, c, f);
        case "unban":
            return FirstError(CheckSingleId(r, c, f, "ban_id", "account_id", "character_id"), CheckText(r, c, f, "reason", MaxReasonLength, true));
        case "broadcast":
            return FirstError(CheckText(r, c, f, "message", MaxBroadcastLength, true), CheckText(r, c, f, "reason", MaxReasonLength, false));
        case "backup": return ValidateSnapshotCmd(r, c, f, "snapshot_id", "label", false);
        case "rollback": return ValidateSnapshotCmd(r, c, f, "snapshot_id", "token", true);
        default: return Fail(c, r, "UNKNOWN_COMMAND", "command_id", "未知指令");
        }
    }

    private static GmCommandValidationResult ValidateSendMail(string r, string c, IDictionary<string, string> f)
    {
        bool hasChar = f.ContainsKey("character_id"), hasOwner = f.ContainsKey("owner");
        if (hasChar == hasOwner) { return Fail(c, r, "MISSING_TARGET", "character_id", "必须且仅能指定 character_id 或 owner"); }
        bool hasItem = f.ContainsKey("item_id") || f.ContainsKey("item");
        bool hasQty = f.ContainsKey("quantity") || f.ContainsKey("qty");
        if (hasItem && !hasQty) { return Fail(c, r, "MISSING_FIELD", "quantity", "发放道具时必须指定 quantity"); }
        return FirstError(
            hasChar ? CheckInt(r, c, f, "character_id", 1L, long.MaxValue, true) : CheckInt(r, c, f, "owner", 0L, long.MaxValue, true),
            CheckAliasInt(r, c, f, "item_id", "item", 1L, long.MaxValue, false),
            CheckAliasInt(r, c, f, "quantity", "qty", MinItemQuantity, MaxItemQuantity, false),
            CheckInt(r, c, f, "gold", 0L, MaxCurrency, false), CheckInt(r, c, f, "cash_point", 0L, MaxCurrency, false),
            CheckText(r, c, f, "title", MaxTitleLength, false), CheckAliasText(r, c, f, "body", "message", MaxBodyLength),
            CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateRates(string r, string c, IDictionary<string, string> f)
    {
        bool hasNamed = f.ContainsKey("exp_rate") || f.ContainsKey("gold_rate") || f.ContainsKey("drop_rate");
        bool hasKv = f.ContainsKey("key") || f.ContainsKey("value");
        if (hasNamed == hasKv) { return Fail(c, r, "INVALID_SCHEMA", "rates", "必须使用命名倍率字段或 key/value 之一"); }
        if (hasNamed)
        {
            return FirstError(CheckDec(r, c, f, "exp_rate", false), CheckDec(r, c, f, "gold_rate", false),
                CheckDec(r, c, f, "drop_rate", false), CheckText(r, c, f, "reason", MaxReasonLength, true));
        }
        if (!f.ContainsKey("key") || !AllowedRateKeys.Contains(f["key"])) { return Fail(c, r, "INVALID_RATE_KEY", "key", "不支持的倍率配置项"); }
        return FirstError(CheckDec(r, c, f, "value", true), CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateMute(string r, string c, IDictionary<string, string> f)
    {
        GmCommandValidationResult targetErr = CheckSingleId(r, c, f, "account_id", "character_id", "id");
        bool hasMin = f.ContainsKey("duration_minutes"), hasSec = f.ContainsKey("seconds");
        if (hasMin == hasSec) { return FirstError(targetErr, Fail(c, r, "MISSING_DURATION", "duration_minutes", "必须指定禁言时长")); }
        return FirstError(targetErr,
            hasMin ? CheckInt(r, c, f, "duration_minutes", 1L, MaxMuteMinutes, true) : CheckInt(r, c, f, "seconds", 0L, MaxMuteSeconds, true),
            CheckText(r, c, f, "reason", MaxReasonLength, true));
    }

    private static GmCommandValidationResult ValidateBan(string r, string c, IDictionary<string, string> f)
    {
        if (f.ContainsKey("duration_minutes") && f.ContainsKey("duration"))
        {
            return Fail(c, r, "CONFLICTING_FIELDS", "duration_minutes", "不能同时指定 duration_minutes 与 duration");
        }
        return FirstError(ValidateTarget(r, c, f), CheckInt(r, c, f, "duration_minutes", 1L, MaxBanMinutes, false),
            CheckInt(r, c, f, "duration", 0L, MaxBanSeconds, false), CheckText(r, c, f, "reason", MaxReasonLength, true));
    }

    private static GmCommandValidationResult ValidateSnapshotCmd(string r, string c, IDictionary<string, string> f,
        string k1, string k2, bool required)
    {
        bool h1 = f.ContainsKey(k1), h2 = f.ContainsKey(k2);
        if (h1 && h2) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (required && !h1 && !h2) { return Fail(c, r, "MISSING_FIELD", k1, "必须指定 " + k1 + " 或 " + k2); }
        GmCommandValidationResult idErr = null;
        if (h1) { idErr = CheckSnapshotId(r, c, k1, f[k1]); }
        else if (h2) { idErr = CheckSnapshotId(r, c, k2, f[k2]); }
        return FirstError(idErr, CheckText(r, c, f, "reason", MaxReasonLength, false));
    }

    private static GmCommandValidationResult ValidateTarget(string r, string c, IDictionary<string, string> f)
    {
        bool hasDirect = f.ContainsKey("account_id") || f.ContainsKey("character_id");
        bool hasTyped = f.ContainsKey("target_type") || f.ContainsKey("target_value");
        if (hasDirect == hasTyped) { return Fail(c, r, "MISSING_TARGET", "account_id", "必须指定目标标识或 target_type/target_value"); }
        if (hasDirect) { return CheckAliasInt(r, c, f, "account_id", "character_id", 1L, long.MaxValue, true); }
        if (!f.ContainsKey("target_type") || !f.ContainsKey("target_value"))
        {
            return Fail(c, r, "MISSING_TARGET", "target_value", "target_type 与 target_value 必须成对出现");
        }
        string type = f["target_type"], val = f["target_value"];
        if (type == "ACCOUNT" || type == "CHARACTER")
        {
            return ParseStrictInt64(val, 1L, long.MaxValue) ? null : Fail(c, r, "OUT_OF_RANGE", "target_value", "目标编号必须为正整数");
        }
        if (type == "IP") { return IsValidIp(val) ? null : Fail(c, r, "INVALID_IP", "target_value", "非法的 IP 地址格式"); }
        return Fail(c, r, "INVALID_TARGET_TYPE", "target_type", "不支持的目标类型");
    }

    private static GmCommandValidationResult CheckSingleId(string r, string c, IDictionary<string, string> f,
        string k1, string k2, string k3)
    {
        string found = null;
        int count = 0;
        if (f.ContainsKey(k1)) { found = k1; count++; }
        if (f.ContainsKey(k2)) { found = k2; count++; }
        if (f.ContainsKey(k3)) { found = k3; count++; }
        return count == 1 ? CheckInt(r, c, f, found, 1L, long.MaxValue, true)
            : Fail(c, r, "MISSING_TARGET", k1, "必须且仅能指定一个目标 ID 字段");
    }

    private static GmCommandValidationResult CheckAliasInt(string r, string c, IDictionary<string, string> f,
        string k1, string k2, long min, long max, bool required)
    {
        bool h1 = f.ContainsKey(k1), h2 = f.ContainsKey(k2);
        if (h1 && h2) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (!h1 && !h2) { return required ? Fail(c, r, "MISSING_FIELD", k1, "必填字段缺失") : null; }
        return CheckInt(r, c, f, h1 ? k1 : k2, min, max, true);
    }

    private static GmCommandValidationResult CheckInt(string r, string c, IDictionary<string, string> f,
        string key, long min, long max, bool required)
    {
        string raw;
        if (!f.TryGetValue(key, out raw)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填整数字段缺失") : null; }
        return ParseStrictInt64(raw, min, max) ? null : Fail(c, r, "OUT_OF_RANGE", key, "字段 " + key + " 超出允许整数范围");
    }

    private static GmCommandValidationResult CheckDec(string r, string c, IDictionary<string, string> f, string key, bool required)
    {
        string raw;
        if (!f.TryGetValue(key, out raw)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填倍率字段缺失") : null; }
        return ParseStrictDecimal(raw, MinRate, MaxRate) ? null : Fail(c, r, "INVALID_RATE", key, "字段 " + key + " 必须为安全范围内的有限十进制数");
    }

    private static GmCommandValidationResult CheckAliasText(string r, string c, IDictionary<string, string> f,
        string k1, string k2, int maxLen)
    {
        if (f.ContainsKey(k1) && f.ContainsKey(k2)) { return Fail(c, r, "CONFLICTING_FIELDS", k1, "不能同时指定 " + k1 + " 与 " + k2); }
        if (f.ContainsKey(k1)) { return CheckText(r, c, f, k1, maxLen, false); }
        return f.ContainsKey(k2) ? CheckText(r, c, f, k2, maxLen, false) : null;
    }

    private static GmCommandValidationResult CheckText(string r, string c, IDictionary<string, string> f,
        string key, int maxLen, bool required)
    {
        string val;
        if (!f.TryGetValue(key, out val)) { return required ? Fail(c, r, "MISSING_FIELD", key, "必填文本字段缺失") : null; }
        if (string.IsNullOrEmpty(val) || val.Trim().Length == 0) { return required ? Fail(c, r, "EMPTY_TEXT", key, "必填文本不能为空") : null; }
        if (val.Length > maxLen) { return Fail(c, r, "TEXT_TOO_LONG", key, "文本长度超过安全上限"); }
        return HasInjection(val) ? Fail(c, r, "INJECTION_PAYLOAD", key, "检测到非法 JSON/脚本注入或控制字符") : null;
    }

    private static GmCommandValidationResult CheckSnapshotId(string r, string c, string key, string val)
    {
        if (string.IsNullOrEmpty(val) || val.Length > MaxSnapshotIdLength || val.Contains(".."))
        {
            return Fail(c, r, "INVALID_SNAPSHOT_ID", key, "快照标识为空、超长或包含路径穿越");
        }
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            bool ok = (ch >= 'A' && ch <= 'Z') || (ch >= 'a' && ch <= 'z') || (ch >= '0' && ch <= '9') || ch == '.' || ch == '_' || ch == '-';
            if (!ok) { return Fail(c, r, "INVALID_SNAPSHOT_ID", key, "快照标识仅允许 [A-Za-z0-9._-]"); }
        }
        return null;
    }

    private static bool ParseStrictInt64(string raw, long min, long max)
    {
        if (string.IsNullOrEmpty(raw)) { return false; }
        for (int i = 0; i < raw.Length; i++) { if (raw[i] < '0' || raw[i] > '9') { return false; } }
        long parsed;
        return long.TryParse(raw, NumberStyles.None, CultureInfo.InvariantCulture, out parsed) && parsed >= min && parsed <= max;
    }

    private static bool ParseStrictDecimal(string raw, decimal min, decimal max)
    {
        if (string.IsNullOrEmpty(raw) || raw[0] == '.' || raw[raw.Length - 1] == '.') { return false; }
        int dots = 0;
        for (int i = 0; i < raw.Length; i++)
        {
            if (raw[i] == '.') { dots++; }
            else if (raw[i] < '0' || raw[i] > '9') { return false; }
        }
        decimal parsed;
        return dots <= 1 && decimal.TryParse(raw, NumberStyles.AllowDecimalPoint, CultureInfo.InvariantCulture, out parsed)
            && parsed >= min && parsed <= max;
    }

    private static bool IsValidIp(string val)
    {
        if (string.IsNullOrEmpty(val) || val.Length > 45) { return false; }
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            bool ok = (ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f') || (ch >= 'A' && ch <= 'F') || ch == '.' || ch == ':';
            if (!ok) { return false; }
        }
        IPAddress parsed;
        return IPAddress.TryParse(val, out parsed);
    }

    private static bool HasCtrl(string val)
    {
        for (int i = 0; i < val.Length; i++) { if (val[i] <= 0x1F || val[i] == 0x7F) { return true; } }
        return false;
    }

    private static bool HasInjection(string val)
    {
        for (int i = 0; i < val.Length; i++)
        {
            char ch = val[i];
            if (ch <= 0x1F || ch == 0x7F || ch == '"' || ch == '\\' || ch == '{' || ch == '}' || ch == '<' || ch == '>') { return true; }
        }
        return false;
    }

    private static string BuildSafeForm(string cmd, IDictionary<string, string> fields)
    {
        var keys = new List<string>(fields.Keys);
        keys.Sort(StringComparer.Ordinal);
        var sb = new StringBuilder("action=").Append(Uri.EscapeDataString(cmd));
        for (int i = 0; i < keys.Count; i++)
        {
            sb.Append("&").Append(Uri.EscapeDataString(keys[i])).Append("=").Append(Uri.EscapeDataString(fields[keys[i]]));
        }
        return sb.ToString();
    }

    private static GmCommandValidationResult Fail(string cmd, string role, string code, string field, string msg)
    {
        return GmCommandValidationResult.Fail(cmd, role, code, field, msg);
    }

    private static GmCommandValidationResult FirstError(params GmCommandValidationResult[] checks)
    {
        for (int i = 0; i < checks.Length; i++) { if (checks[i] != null) { return checks[i]; } }
        return null;
    }

    private static HashSet<string> SetOf(params string[] items)
    {
        return new HashSet<string>(items, StringComparer.Ordinal);
    }

    // --- 4. Batch dry-run report text summary, canonical JSON, SHA-256 digest & atomic export ---

    internal static string FormatSummaryText(GmBatchDryRunReport report)
    {
        if (report == null)
        {
            throw new ArgumentNullException("report");
        }
        var sb = new StringBuilder();
        sb.AppendLine("GM 批量预演报告");
        sb.AppendLine("操作者：" + report.OperatorId + "（" + report.OperatorRole + "）");
        sb.AppendLine("总计：" + report.TotalCount + " | 通过：" + report.ValidCount
            + " | 失败：" + report.ErrorCount + " | 冲突：" + report.ConflictCount);
        sb.AppendLine("门禁状态：" + (report.CanCommit ? "ALLOW" : "BLOCK") + "（" + report.GateReason + "）");
        AppendItemLines(sb, report.Items);
        AppendConflictLines(sb, report.Conflicts);
        AppendRollbackLines(sb, report.RollbackManifest);
        return sb.ToString();
    }

    private static string FormatItemState(GmBatchDryRunItemResult item)
    {
        if (!item.Passed)
        {
            return "FAIL";
        }
        return item.HasConflict ? "CONFLICT" : "PASS";
    }

    private static void AppendItemLines(StringBuilder sb, List<GmBatchDryRunItemResult> items)
    {
        sb.AppendLine("[预演明细]");
        for (int i = 0; i < items.Count; i++)
        {
            var item = items[i];
            string state = FormatItemState(item);
            sb.AppendLine("#" + item.Sequence + " [" + state + "] " + item.Action
                + " -> " + item.TargetScope + " | " + item.ImpactSummary);
            for (int e = 0; e < item.Errors.Count; e++)
            {
                sb.AppendLine("  - 错误：" + item.Errors[e]);
            }
        }
    }

    private static void AppendConflictLines(StringBuilder sb, List<GmBatchConflict> conflicts)
    {
        if (conflicts.Count == 0)
        {
            return;
        }
        sb.AppendLine("[冲突清单]");
        for (int i = 0; i < conflicts.Count; i++)
        {
            var c = conflicts[i];
            sb.AppendLine("#" + c.FirstSequence + " <-> #" + c.SecondSequence
                + " [" + c.ConflictType + "] " + c.Reason);
        }
    }

    private static void AppendRollbackLines(StringBuilder sb, List<RollbackManifestEntry> manifest)
    {
        sb.AppendLine("[回滚清单]");
        for (int i = 0; i < manifest.Count; i++)
        {
            var m = manifest[i];
            sb.AppendLine("#" + m.Sequence + " " + m.SourceAction + " (" + m.TargetScope
                + ") -> " + m.SuggestedRollbackAction + " | " + m.Guidance);
        }
    }

    internal static string FormatJson(GmBatchDryRunReport report)
    {
        if (report == null)
        {
            throw new ArgumentNullException("report");
        }
        var sb = new StringBuilder(512);
        sb.Append("{");
        AppendJsonPair(sb, "operatorRole", report.OperatorRole, false);
        AppendJsonPair(sb, "operatorId", report.OperatorId, true);
        AppendJsonInt(sb, "totalCount", report.TotalCount, true);
        AppendJsonInt(sb, "validCount", report.ValidCount, true);
        AppendJsonInt(sb, "errorCount", report.ErrorCount, true);
        AppendJsonInt(sb, "conflictCount", report.ConflictCount, true);
        AppendJsonBool(sb, "canCommit", report.CanCommit, true);
        AppendJsonPair(sb, "gateReason", report.GateReason, true);
        AppendJsonItems(sb, report.Items);
        AppendJsonConflicts(sb, report.Conflicts);
        AppendJsonRollback(sb, report.RollbackManifest);
        sb.Append("}");
        return sb.ToString();
    }

    private static void AppendJsonItems(StringBuilder sb, List<GmBatchDryRunItemResult> items)
    {
        sb.Append(",\"items\":[");
        for (int i = 0; i < items.Count; i++)
        {
            if (i > 0)
            {
                sb.Append(",");
            }
            var item = items[i];
            sb.Append("{");
            AppendJsonInt(sb, "sequence", item.Sequence, false);
            AppendJsonPair(sb, "action", item.Action, true);
            AppendJsonPair(sb, "targetScope", item.TargetScope, true);
            AppendJsonBool(sb, "passed", item.Passed, true);
            AppendJsonBool(sb, "hasConflict", item.HasConflict, true);
            AppendJsonPair(sb, "impactSummary", item.ImpactSummary, true);
            AppendJsonStringArray(sb, "errors", item.Errors);
            sb.Append("}");
        }
        sb.Append("]");
    }

    private static void AppendJsonConflicts(StringBuilder sb, List<GmBatchConflict> conflicts)
    {
        sb.Append(",\"conflicts\":[");
        for (int i = 0; i < conflicts.Count; i++)
        {
            if (i > 0)
            {
                sb.Append(",");
            }
            var c = conflicts[i];
            sb.Append("{");
            AppendJsonInt(sb, "firstSequence", c.FirstSequence, false);
            AppendJsonInt(sb, "secondSequence", c.SecondSequence, true);
            AppendJsonPair(sb, "targetScope", c.TargetScope, true);
            AppendJsonPair(sb, "conflictType", c.ConflictType, true);
            AppendJsonPair(sb, "reason", c.Reason, true);
            sb.Append("}");
        }
        sb.Append("]");
    }

    private static void AppendJsonRollback(StringBuilder sb, List<RollbackManifestEntry> manifest)
    {
        sb.Append(",\"rollbackManifest\":[");
        for (int i = 0; i < manifest.Count; i++)
        {
            if (i > 0)
            {
                sb.Append(",");
            }
            var m = manifest[i];
            sb.Append("{");
            AppendJsonInt(sb, "sequence", m.Sequence, false);
            AppendJsonPair(sb, "sourceAction", m.SourceAction, true);
            AppendJsonPair(sb, "targetScope", m.TargetScope, true);
            AppendJsonPair(sb, "suggestedRollbackAction", m.SuggestedRollbackAction, true);
            AppendJsonBool(sb, "autoReversible", m.AutoReversible, true);
            AppendJsonBool(sb, "highRisk", m.HighRisk, true);
            AppendJsonPair(sb, "guidance", m.Guidance, true);
            sb.Append("}");
        }
        sb.Append("]");
    }

    private static void AppendJsonStringArray(StringBuilder sb, string key, List<string> values)
    {
        sb.Append(",\"").Append(key).Append("\":[");
        for (int i = 0; i < values.Count; i++)
        {
            if (i > 0)
            {
                sb.Append(",");
            }
            sb.Append("\"").Append(EscapeJson(values[i])).Append("\"");
        }
        sb.Append("]");
    }

    private static void AppendJsonPair(StringBuilder sb, string key, string value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":\"").Append(EscapeJson(value)).Append("\"");
    }

    private static void AppendJsonInt(StringBuilder sb, string key, int value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":").Append(value.ToString(CultureInfo.InvariantCulture));
    }

    private static void AppendJsonBool(StringBuilder sb, string key, bool value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":").Append(value ? "true" : "false");
    }

    private static string EscapeJson(string input)
    {
        if (string.IsNullOrEmpty(input))
        {
            return string.Empty;
        }
        var sb = new StringBuilder(input.Length + 8);
        for (int i = 0; i < input.Length; i++)
        {
            char ch = input[i];
            string simple = GetSimpleJsonEscape(ch);
            if (simple != null)
            {
                sb.Append(simple);
            }
            else if (ch < 0x20 || ch == 0x7F)
            {
                sb.Append("\\u").Append(((int)ch).ToString("x4", CultureInfo.InvariantCulture));
            }
            else
            {
                sb.Append(ch);
            }
        }
        return sb.ToString();
    }

    internal static string ComputeReportDigest(GmBatchDryRunReport report)
    {
        string canonicalJson = FormatJson(report);
        byte[] payload = Encoding.UTF8.GetBytes(canonicalJson);
        using (var sha = SHA256.Create())
        {
            byte[] hash = sha.ComputeHash(payload);
            var hex = new StringBuilder(hash.Length * 2);
            for (int i = 0; i < hash.Length; i++)
            {
                hex.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
            }
            return hex.ToString();
        }
    }

    internal static string ExportReportAtomic(string filePath, GmBatchDryRunReport report)
    {
        if (string.IsNullOrWhiteSpace(filePath))
        {
            throw new ArgumentException("审计报告输出路径不能为空。", "filePath");
        }
        string json = FormatJson(report);
        GmBookmarkStore.WriteRowsAtomic(filePath, new List<string> { json });
        return ComputeReportDigest(report);
    }
}
}
