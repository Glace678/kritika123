// 【模块职责】定义离线批量操作快照、条目与核对结果的数据结构。
// 【上游入口与下游输出】GmAuditSnapshots 建立快照，离线报告和 JSON 输出读取相同字段。
// 【线程模型与不变量】每次导出独立持有输入；不依赖联网、窗口或全局会话。
// 【安全修改指南（供人类与轻量 AI 阅读）】变更字段应同时核对原有 JSON 字段顺序和正常快照回读。
using System;
using System.Collections.Generic;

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
}
