// 【模块职责】提供独立于内存诊断的 GM 批量操作 SHA-256 链式审计快照导出、离线复验与安全原子落盘。
// 【上游入口与下游输出】接收批量预演或执行条目，输出确定性 JSON 快照文件与离线链式校验结果，不触碰 GmViewDiagnostics。
// 【线程模型与不变量】无共享可变静态状态，纯函数计算与同目录唯一 .tmp 原子落盘可安全并发调用；严禁写入明文口令或令牌。
// 【安全修改指南（供人类与轻量 AI 阅读）】保持 C# 5 / .NET 4.0+ 零第三方依赖，修改后须通过 L152_AuditSnapshotChainTest 与 GmViewDiagnosticsTest。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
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

internal static partial class GmBatchAuditExporter
{
    internal const string SchemaVersion = "1.0";
    internal const string UtcFormat = "yyyy-MM-dd'T'HH:mm:ss.fff'Z'";
    internal const string GenesisSha256 =
        "0000000000000000000000000000000000000000000000000000000000000000";

    private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
    private static readonly char[] PathSeparators = { '/', '\\' };
    private static readonly HashSet<string> ReservedDeviceNames = new HashSet<string>(
        new[]
        {
            "CON", "PRN", "AUX", "NUL", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6",
            "COM7", "COM8", "COM9", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9"
        },
        StringComparer.OrdinalIgnoreCase);

    private static readonly string[] SensitiveKeyMarkers =
    {
        "password", "passwd", "pwd", "token", "secret",
        "credential", "apikey", "api_key", "private_key", "auth_header", "cookie"
    };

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
}
}
