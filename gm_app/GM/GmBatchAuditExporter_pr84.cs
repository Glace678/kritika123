// 【模块职责】将 GM 批量预演报告与回滚清单导出为中文摘要、确定性 JSON 与 SHA-256 审计指纹。
// 【上下游】消费 GmBookmarks.cs 生成的 GmBatchDryRunReport，输出供运维核对或原子落盘。
// 【不变量】纯内存格式化与原子文件落盘，不发起任何网络请求，无第三方序列化依赖。
// 【复核】通过 gm_app/tests/L152_BatchDryRunTest.cs 验证文本摘要、JSON 导出与指纹稳定性。
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;

namespace Kritika
{
internal static partial class GmBatchAuditExporter
{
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

    static string FormatItemState(GmBatchDryRunItemResult item)
    {
        if (!item.Passed)
        {
            return "FAIL";
        }
        return item.HasConflict ? "CONFLICT" : "PASS";
    }

    static void AppendItemLines(StringBuilder sb, List<GmBatchDryRunItemResult> items)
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

    static void AppendConflictLines(StringBuilder sb, List<GmBatchConflict> conflicts)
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

    static void AppendRollbackLines(StringBuilder sb, List<RollbackManifestEntry> manifest)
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

    static void AppendJsonItems(StringBuilder sb, List<GmBatchDryRunItemResult> items)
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

    static void AppendJsonConflicts(StringBuilder sb, List<GmBatchConflict> conflicts)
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

    static void AppendJsonRollback(StringBuilder sb, List<RollbackManifestEntry> manifest)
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

    static void AppendJsonStringArray(StringBuilder sb, string key, List<string> values)
    {
        sb.Append(",\"").Append(key).Append("\":[");
        for (int i = 0; i < values.Count; i++)
        {
            if (i > 0)
            {
                sb.Append(",");
            }
            sb.Append("\"").Append(EscapeDryRunJson(values[i])).Append("\"");
        }
        sb.Append("]");
    }

    static void AppendJsonPair(StringBuilder sb, string key, string value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":\"").Append(EscapeDryRunJson(value)).Append("\"");
    }

    static void AppendJsonInt(StringBuilder sb, string key, int value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":").Append(value.ToString(CultureInfo.InvariantCulture));
    }

    static void AppendJsonBool(StringBuilder sb, string key, bool value, bool comma)
    {
        if (comma)
        {
            sb.Append(",");
        }
        sb.Append("\"").Append(key).Append("\":").Append(value ? "true" : "false");
    }

    static string EscapeDryRunJson(string input)
    {
        if (string.IsNullOrEmpty(input))
        {
            return "";
        }
        var sb = new StringBuilder(input.Length + 8);
        for (int i = 0; i < input.Length; i++)
        {
            char ch = input[i];
            if (ch == '\\')
            {
                sb.Append("\\\\");
            }
            else if (ch == '"')
            {
                sb.Append("\\\"");
            }
            else if (ch == '\r')
            {
                sb.Append("\\r");
            }
            else if (ch == '\n')
            {
                sb.Append("\\n");
            }
            else if (ch == '\t')
            {
                sb.Append("\\t");
            }
            else if (ch < 0x20)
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

    internal static GmAuditSnapshot CreateDryRunSnapshot(
        GmBatchDryRunReport report, IList<GmBatchBookmarkItem> sourceItems, string batchId, DateTime exportedUtc)
    {
        if (report == null)
        {
            throw new ArgumentNullException("report");
        }
        List<GmBatchDryRunItemResult> items = report.Items ?? new List<GmBatchDryRunItemResult>();
        if (sourceItems != null && sourceItems.Count != items.Count)
        {
            throw new ArgumentException("原始批量条目数与预演报告明细数不一致。", "sourceItems");
        }
        List<GmAuditEntryInput> inputs = BuildDryRunAuditInputs(items, sourceItems);
        return CreateSnapshot(
            batchId, exportedUtc, report.OperatorId, report.OperatorRole, true, report.CanCommit, inputs);
    }

    static List<GmAuditEntryInput> BuildDryRunAuditInputs(
        List<GmBatchDryRunItemResult> items, IList<GmBatchBookmarkItem> sourceItems)
    {
        var inputs = new List<GmAuditEntryInput>(items.Count);
        for (int i = 0; i < items.Count; i++)
        {
            GmBatchDryRunItemResult item = items[i];
            if (item == null)
            {
                throw new ArgumentException("预演报告包含空明细项。", "report");
            }
            IDictionary<string, string> parameters = ResolveDryRunItemParams(item, sourceItems, i);
            inputs.Add(new GmAuditEntryInput
            {
                Action = string.IsNullOrWhiteSpace(item.Action) ? "unknown" : item.Action,
                TargetScope = string.IsNullOrWhiteSpace(item.TargetScope) ? "unknown" : item.TargetScope,
                Valid = item.Passed,
                Conflict = item.HasConflict,
                Parameters = parameters
            });
        }
        return inputs;
    }

    static IDictionary<string, string> ResolveDryRunItemParams(
        GmBatchDryRunItemResult item, IList<GmBatchBookmarkItem> sourceItems, int index)
    {
        if (sourceItems != null && sourceItems[index] != null && sourceItems[index].Parameters != null)
        {
            return sourceItems[index].Parameters;
        }
        return item.Parameters;
    }

    static string BuildDefaultDryRunBatchId(GmBatchDryRunReport report)
    {
        string digest = ComputeReportDigest(report);
        return "dryrun-" + digest.Substring(0, 16);
    }

    internal static GmAuditSnapshot ExportReportAtomic(
        string baseDir, string targetPath, GmBatchDryRunReport report,
        IList<GmBatchBookmarkItem> sourceItems, string batchId, DateTime exportedUtc, out string writtenPath)
    {
        if (report == null)
        {
            throw new ArgumentNullException("report");
        }
        ValidateExportPath(baseDir, targetPath);
        GmAuditSnapshot snapshot = CreateDryRunSnapshot(report, sourceItems, batchId, exportedUtc);
        GmAuditVerificationResult check = VerifyAuditChain(snapshot);
        if (!check.IsValid)
        {
            throw new InvalidOperationException("批量预演审计链自检失败：" + check.Reason);
        }
        writtenPath = ExportSnapshotToFile(snapshot, baseDir, targetPath);
        return snapshot;
    }

    internal static string ExportReportAtomic(string baseDir, string targetPath, GmBatchDryRunReport report)
    {
        if (report == null)
        {
            throw new ArgumentNullException("report");
        }
        string writtenPath;
        GmAuditSnapshot snapshot = ExportReportAtomic(
            baseDir, targetPath, report, null, BuildDefaultDryRunBatchId(report), DateTime.UtcNow, out writtenPath);
        return snapshot.HeadSha256;
    }

    internal static string ExportReportAtomic(string filePath, GmBatchDryRunReport report)
    {
        return ExportReportAtomic(Environment.CurrentDirectory, filePath, report);
    }
}
}
