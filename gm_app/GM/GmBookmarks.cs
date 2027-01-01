// 【模块职责】维护最多 32 条服务器地址书签，并提供零副作用 GM 批量指令预演、冲突检测与回滚清单引擎。
// 【上下游】GM 连接栏复用 ParseServer 读写 servers.txt；批量运维与审计导出消费 GmBatchDryRunReport。
// 【不变量】单条坏行与超长文件不影响其余书签；Dry-Run 零网络写副作用，未全绿门禁 100% 阻断提交。
// 【复核】用 IsolatedTransport --local-bookmarks 与 L152_BatchDryRunTest 在独立目录验证，不联系服务器。
using System;
using System.Collections;
using System.Collections.Generic;
using System.Globalization;
using System.IO;

namespace Kritika
{
internal sealed partial class GMApp
{
    const int BookmarkLimit = 32;
    const int BookmarkMaxReadLines = 4096;

    void LoadBookmarks()
    {
        if (!File.Exists(bookmarks)) { return; }
        try
        {
            int skipped = ReadBookmarkRows(File.ReadLines(bookmarks));
            if (skipped > 0) { info.Text = "已跳过 " + skipped + " 条格式错误的地址，其余收藏已加载。"; }
        }
        catch (IOException) { info.Text = "收藏文件读取失败，仍可直接输入服务器地址。"; }
        catch (UnauthorizedAccessException) { info.Text = "没有读取收藏文件的权限，仍可直接输入服务器地址。"; }
    }

    int ReadBookmarkRows(IEnumerable<string> rows)
    {
        int scanned;
        return GmBookmarkStore.ReadRows(rows, BookmarkLimit, BookmarkMaxReadLines,
            NormalizeServerRow, server.Items, out scanned);
    }

    static string NormalizeServerRow(string row) { return ParseServer(row).AbsoluteUri; }

    void SaveBookmark()
    {
        try
        {
            string address = ParseServer(server.Text).AbsoluteUri;
            bool add = !server.Items.Contains(address);
            if (add && server.Items.Count >= BookmarkLimit)
            {
                info.Text = "已收藏 32 个地址，本次未保存。";
                return;
            }
            var rows = new List<string>();
            foreach (string row in server.Items) { rows.Add(row); }
            if (add) { rows.Add(address); }
            WriteBookmarkRows(rows);
            if (add) { server.Items.Add(address); }
            info.Text = "已保存服务器地址";
        }
        catch (FormatException) { info.Text = "无法收藏：请检查本机或局域网地址格式。"; }
        catch (IOException) { info.Text = "收藏未写入，已有列表未更改。"; }
        catch (UnauthorizedAccessException) { info.Text = "没有写入收藏文件的权限，已有列表未更改。"; }
    }

    void WriteBookmarkRows(List<string> rows) { GmBookmarkStore.WriteRowsAtomic(bookmarks, rows); }

    internal static GmBatchPreviewReport PreviewCommandBookmarkBatch(string operatorRole,
        IEnumerable<GmBatchCommandRequest> batch)
    {
        return GmBatchAuditExporter.PreviewBatch(operatorRole, batch);
    }

    internal GmBatchPreviewReport PreviewActiveCommandBatch(IEnumerable<GmBatchCommandRequest> batch)
    {
        string role = active != null ? active.Role : string.Empty;
        GmBatchPreviewReport report = PreviewCommandBookmarkBatch(role, batch);
        info.Text = report.AllPassed
            ? "批量书签预演通过：" + report.AcceptedCount + "/" + report.TotalCount + " 条合法，未发送网络请求。"
            : "批量书签预演拦截：" + report.RejectedCount + "/" + report.TotalCount + " 条异常，已阻断发送。";
        return report;
    }
}

internal static class GmBookmarkStore
{
    internal const int DefaultBookmarkLimit = 32;
    internal const int DefaultMaxReadLines = 4096;

    internal static int ReadRows(IEnumerable<string> rows, int limit, int maxReadLines,
        Func<string, string> normalize, IList target, out int scanned)
    {
        scanned = 0;
        if (rows == null || target == null || normalize == null || limit <= 0 || maxReadLines <= 0) { return 0; }
        int skipped = 0;
        foreach (string row in rows)
        {
            if (target.Count >= limit || scanned >= maxReadLines) { break; }
            scanned++;
            if (!TryAppendNormalized(row, normalize, target)) { skipped++; }
        }
        return skipped;
    }

    static bool TryAppendNormalized(string row, Func<string, string> normalize, IList target)
    {
        if (string.IsNullOrWhiteSpace(row)) { return false; }
        string canonical;
        try { canonical = normalize(row); }
        catch (FormatException) { return false; }
        if (string.IsNullOrWhiteSpace(canonical)) { return false; }
        if (!target.Contains(canonical)) { target.Add(canonical); }
        return true;
    }

    internal static void WriteRowsAtomic(string filePath, IList<string> rows)
    {
        if (string.IsNullOrWhiteSpace(filePath)) { throw new ArgumentException("书签路径不能为空。", "filePath"); }
        string folder = Path.GetDirectoryName(filePath);
        string stagedName = Guid.NewGuid().ToString("N") + ".tmp";
        string staged = stagedName;
        if (!string.IsNullOrWhiteSpace(folder))
        {
            Directory.CreateDirectory(folder);
            staged = Path.Combine(folder, stagedName);
        }
        try
        {
            File.WriteAllLines(staged, rows ?? new List<string>());
            if (File.Exists(filePath)) { File.Replace(staged, filePath, null); }
            else { File.Move(staged, filePath); }
        }
        finally { File.Delete(staged); }
    }
}

internal sealed class GmBatchBookmarkItem
{
    public int Sequence;
    public string Action = "", TargetId = "", Note = "", ParseError = "";
    public Dictionary<string, string> Parameters = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
}
internal sealed class GmBatchDryRunItemResult
{
    public int Sequence;
    public string Action = "", TargetScope = "", ConflictKey = "", ImpactSummary = "";
    public bool Passed, HasConflict;
    public List<string> Errors = new List<string>();
    public Dictionary<string, string> Parameters = new Dictionary<string, string>(StringComparer.Ordinal);
}
internal sealed class GmBatchConflict
{
    public int FirstSequence, SecondSequence;
    public string TargetScope = "", ConflictType = "", Reason = "";
}
internal sealed class RollbackManifestEntry
{
    public int Sequence;
    public string SourceAction = "", TargetScope = "", SuggestedRollbackAction = "", Guidance = "";
    public bool AutoReversible, HighRisk;
}
internal sealed class GmBatchDryRunReport
{
    public string OperatorRole = "", OperatorId = "", GateReason = "";
    public int TotalCount, ValidCount, ErrorCount, ConflictCount;
    public bool CanCommit;
    public List<GmBatchDryRunItemResult> Items = new List<GmBatchDryRunItemResult>();
    public List<GmBatchConflict> Conflicts = new List<GmBatchConflict>();
    public List<RollbackManifestEntry> RollbackManifest = new List<RollbackManifestEntry>();
}

internal static class GmCommandSchemaValidator
{
    static readonly HashSet<string> StandardActions = new HashSet<string>(StringComparer.Ordinal) { "edit_character", "send_mail", "recall_mail", "rates", "kick", "mute", "ban", "unban", "broadcast" };
    static readonly HashSet<string> SuperAdminOnlyActions = new HashSet<string>(StringComparer.Ordinal) { "backup", "rollback" };
    static readonly HashSet<string> AllowedRateKeys = new HashSet<string>(StringComparer.Ordinal) { "experience", "gold", "drop", "enhance", "raid", "water", "fishing", "fatigue", "enforce", "observe", "correct", "quarantine", "suspend" };
    static readonly HashSet<string> AllowedTargetTypes = new HashSet<string>(StringComparer.Ordinal) { "ACCOUNT", "CHARACTER", "IP" };
    static readonly string[] InjectionTokens = new string[] { ";--", "/*", "*/", "union select", "drop table", "$(", "`", "&&", "||", "../" };

    internal static void Validate(string operatorRole, string operatorId, GmBatchBookmarkItem item, List<string> errors)
    {
        if (item == null) { errors.Add("指令项为空"); return; }
        if (!string.IsNullOrWhiteSpace(item.ParseError)) { errors.Add(item.ParseError); return; }
        if (string.IsNullOrWhiteSpace(operatorId) || HasUnsafeText(operatorId, 64)) { errors.Add("操作者标识非法"); }
        string action = (item.Action ?? "").Trim();
        if (!CheckActionAndRole(operatorRole, action, errors)) { return; }
        CheckSafeParameters(item, errors);
        ValidateActionPayload(action, item, errors);
    }

    static bool CheckActionAndRole(string role, string action, List<string> errors)
    {
        bool isStandard = StandardActions.Contains(action), isSuper = SuperAdminOnlyActions.Contains(action);
        if (!isStandard && !isSuper) { errors.Add("未知指令不在白名单内：" + action); return false; }
        if (role == "SUPER_ADMIN" || (role == "GM_OPERATOR" && isStandard)) { return true; }
        errors.Add("角色 " + (role ?? "UNKNOWN") + " 无权执行 " + action);
        return false;
    }

    static void CheckSafeParameters(GmBatchBookmarkItem item, List<string> errors)
    {
        if (!string.IsNullOrEmpty(item.TargetId) && HasUnsafeText(item.TargetId, 128)) { errors.Add("目标标识包含非法控制字符或注入特征"); }
        if (item.Parameters == null) { return; }
        foreach (KeyValuePair<string, string> pair in item.Parameters)
        {
            if (HasUnsafeText(pair.Key, 64) || HasUnsafeText(pair.Value, 1024)) { errors.Add("参数 " + pair.Key + " 包含非法控制字符、超长内容或注入特征"); }
        }
    }

    internal static bool HasUnsafeText(string text, int maxLength)
    {
        if (string.IsNullOrEmpty(text)) { return false; }
        if (text.Length > maxLength) { return true; }
        for (int i = 0; i < text.Length; i++) { if (char.IsControl(text[i])) { return true; } }
        string lowered = text.ToLowerInvariant();
        for (int i = 0; i < InjectionTokens.Length; i++) { if (lowered.IndexOf(InjectionTokens[i], StringComparison.Ordinal) >= 0) { return true; } }
        return false;
    }

    static void ValidateActionPayload(string action, GmBatchBookmarkItem item, List<string> errors)
    {
        var p = item.Parameters ?? new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        switch (action)
        {
            case "edit_character":
                RequireRangeLong(p, "id", 1, long.MaxValue, true, errors);
                RequireRangeLong(p, "level", 1, 100, false, errors);
                RequireRangeLong(p, "gold", 0, 999999999, false, errors);
                RequireRangeLong(p, "cash_point", 0, 999999999, false, errors);
                RequireRangeLong(p, "vip_step", 0, 20, false, errors);
                break;
            case "send_mail": ValidateSendMail(p, errors); break;
            case "recall_mail": RequireRangeLong(p, "mail_id", 1, long.MaxValue, true, errors); break;
            case "rates": ValidateRates(p, errors); break;
            case "kick": ValidateTargetPair(p, errors); break;
            case "mute": RequireRangeLong(p, "id", 1, long.MaxValue, true, errors); RequireRangeLong(p, "seconds", 0, 2592000, true, errors); break;
            case "ban": ValidateTargetPair(p, errors); RequireRangeLong(p, "duration", 0, 315360000, true, errors); break;
            case "unban": ValidateUnban(p, item.TargetId, errors); break;
            case "broadcast": RequireNonEmpty(p, "message", 500, errors); break;
            case "rollback": RequireNonEmpty(p, "token", 128, errors); break;
        }
    }

    static void ValidateSendMail(Dictionary<string, string> p, List<string> errors)
    {
        RequireRangeLong(p, "owner", 0, long.MaxValue, true, errors);
        RequireNonEmpty(p, "title", 120, errors);
        RequireNonEmpty(p, "message", 1000, errors);
        RequireRangeLong(p, "gold", 0, 999999999, false, errors);
        bool hasItem = !string.IsNullOrWhiteSpace(GetParam(p, "item"));
        RequireRangeLong(p, "qty", hasItem ? 1 : 0, 9999, hasItem, errors);
    }
    static void ValidateRates(Dictionary<string, string> p, List<string> errors)
    {
        string key = GetParam(p, "key");
        if (!AllowedRateKeys.Contains(key)) { errors.Add("rates.key 不在白名单内：" + key); }
        double val;
        if (!double.TryParse(GetParam(p, "value"), NumberStyles.Float, CultureInfo.InvariantCulture, out val)
            || double.IsNaN(val) || double.IsInfinity(val) || val < 0.0 || val > 10000.0) { errors.Add("rates.value 必须为 [0, 10000] 有限数值"); }
    }
    static void ValidateTargetPair(Dictionary<string, string> p, List<string> errors)
    {
        string tType = GetParam(p, "target_type");
        if (!AllowedTargetTypes.Contains(tType)) { errors.Add("target_type 非法：" + tType); }
        RequireNonEmpty(p, "target_value", 128, errors);
    }
    static void ValidateUnban(Dictionary<string, string> p, string targetId, List<string> errors)
    {
        bool hasBanId = !string.IsNullOrWhiteSpace(GetParam(p, "ban_id"));
        bool hasTarget = !string.IsNullOrWhiteSpace(GetParam(p, "target_type")) || !string.IsNullOrWhiteSpace(GetParam(p, "target_value"));
        if (!hasBanId && !hasTarget && string.IsNullOrWhiteSpace(targetId)) { errors.Add("unban 必须提供 ban_id 或目标标识"); return; }
        if (hasBanId) { RequireRangeLong(p, "ban_id", 1, long.MaxValue, true, errors); }
        if (hasTarget) { ValidateTargetPair(p, errors); }
    }
    static void RequireRangeLong(Dictionary<string, string> p, string key, long min, long max, bool required, List<string> errors)
    {
        string raw = GetParam(p, key);
        if (string.IsNullOrWhiteSpace(raw)) { if (required) { errors.Add("缺少必填参数：" + key); } return; }
        long parsed;
        if (!long.TryParse(raw, NumberStyles.Integer, CultureInfo.InvariantCulture, out parsed) || parsed < min || parsed > max)
        { errors.Add("参数 " + key + " 超出合法范围 [" + min + ", " + max + "]"); }
    }
    static void RequireNonEmpty(Dictionary<string, string> p, string key, int maxLen, List<string> errors)
    {
        string raw = GetParam(p, key);
        if (string.IsNullOrWhiteSpace(raw) || raw.Length > maxLen) { errors.Add("参数 " + key + " 必须非空且长度不超过 " + maxLen); }
    }
    internal static string GetParam(Dictionary<string, string> p, string key)
    {
        string value;
        return (p != null && p.TryGetValue(key, out value) && value != null) ? value.Trim() : "";
    }
}

internal static class GmBatchDryRunEngine
{
    internal static List<GmBatchBookmarkItem> ParseBatchBookmarks(IEnumerable<string> lines)
    {
        var items = new List<GmBatchBookmarkItem>();
        if (lines == null) { return items; }
        int lineNumber = 0;
        foreach (string rawLine in lines)
        {
            if (lineNumber >= GmBookmarkStore.DefaultMaxReadLines) { break; }
            lineNumber++;
            if (string.IsNullOrWhiteSpace(rawLine)) { continue; }
            string trimmed = rawLine.Trim();
            if (!trimmed.StartsWith("#", StringComparison.Ordinal)) { items.Add(ParseSingleLine(lineNumber, trimmed)); }
        }
        return items;
    }
    static GmBatchBookmarkItem ParseSingleLine(int lineNumber, string line)
    {
        var item = new GmBatchBookmarkItem { Sequence = lineNumber };
        string[] parts = line.Split('|');
        item.Action = parts[0].Trim();
        if (string.IsNullOrWhiteSpace(item.Action)) { item.ParseError = "第 " + lineNumber + " 行缺少指令 action"; return item; }
        if (parts.Length >= 2 && !string.IsNullOrWhiteSpace(parts[1])) { ParseParameters(lineNumber, parts[1], item); }
        if (parts.Length >= 3) { item.Note = parts[2].Trim(); }
        return item;
    }
    static void ParseParameters(int lineNumber, string segment, GmBatchBookmarkItem item)
    {
        string[] pairs = segment.Split(';');
        for (int i = 0; i < pairs.Length; i++)
        {
            string entry = pairs[i].Trim();
            if (entry.Length == 0) { continue; }
            int eq = entry.IndexOf('=');
            if (eq <= 0) { item.ParseError = "第 " + lineNumber + " 行参数格式错误：" + entry; return; }
            item.Parameters[entry.Substring(0, eq).Trim()] = entry.Substring(eq + 1).Trim();
        }
    }
    internal static GmBatchDryRunReport DryRunBatch(string operatorRole, string operatorId, IList<GmBatchBookmarkItem> items)
    {
        var report = new GmBatchDryRunReport { OperatorRole = operatorRole ?? "", OperatorId = operatorId ?? "" };
        if (items == null || items.Count == 0) { report.CanCommit = false; report.GateReason = "空批次拒绝提交"; return report; }
        report.TotalCount = items.Count;
        for (int i = 0; i < items.Count; i++) { EvaluateItem(report, items[i], i + 1); }
        DetectConflicts(report);
        FinalizeGate(report);
        return report;
    }
    static void EvaluateItem(GmBatchDryRunReport report, GmBatchBookmarkItem item, int fallbackSeq)
    {
        int seq = (item != null && item.Sequence > 0) ? item.Sequence : fallbackSeq;
        string action = (item != null && item.Action != null) ? item.Action.Trim() : "";
        var result = new GmBatchDryRunItemResult { Sequence = seq, Action = action };
        if (item != null && item.Parameters != null)
        {
            foreach (KeyValuePair<string, string> pair in item.Parameters) { result.Parameters[pair.Key] = pair.Value; }
        }
        GmCommandSchemaValidator.Validate(report.OperatorRole, report.OperatorId, item, result.Errors);
        result.TargetScope = ResolveScope(action, item);
        result.ConflictKey = (action == "rates" && item != null)
            ? (result.TargetScope + ":" + GmCommandSchemaValidator.GetParam(item.Parameters, "key")) : result.TargetScope;
        result.Passed = result.Errors.Count == 0;
        if (result.Passed)
        {
            report.ValidCount++;
            result.ImpactSummary = "目标 " + result.TargetScope + " 执行 " + action;
            report.RollbackManifest.Add(BuildRollbackEntry(seq, action, result.TargetScope, item));
        }
        else { report.ErrorCount++; result.ImpactSummary = "校验未通过（" + result.Errors.Count + " 项错误）"; }
        report.Items.Add(result);
    }
    static string ResolveScope(string action, GmBatchBookmarkItem item)
    {
        if (item == null) { return "unknown:null"; }
        var p = item.Parameters;
        switch (action)
        {
            case "edit_character": case "mute": return "character:" + GmCommandSchemaValidator.GetParam(p, "id");
            case "send_mail": string owner = GmCommandSchemaValidator.GetParam(p, "owner"); return owner == "0" ? "mail:0" : "character:" + owner;
            case "recall_mail": return "mail:" + GmCommandSchemaValidator.GetParam(p, "mail_id");
            case "rates": return "server:rates";
            case "broadcast": return "server:broadcast";
            case "backup": case "rollback": return "server:snapshot";
            case "kick": case "ban": case "unban": return ResolveAccountOrTargetScope(p, item.TargetId);
            default: return "unknown:" + action;
        }
    }
    static string ResolveAccountOrTargetScope(Dictionary<string, string> p, string targetId)
    {
        string tType = GmCommandSchemaValidator.GetParam(p, "target_type"), tVal = GmCommandSchemaValidator.GetParam(p, "target_value");
        if (tType == "CHARACTER" && tVal.Length > 0) { return "character:" + tVal; }
        if (tType == "ACCOUNT" && tVal.Length > 0) { return "account:" + tVal; }
        if (tType == "IP" && tVal.Length > 0) { return "ip:" + tVal; }
        if (!string.IsNullOrWhiteSpace(targetId)) { return "account:" + targetId.Trim(); }
        string banId = GmCommandSchemaValidator.GetParam(p, "ban_id");
        return banId.Length > 0 ? "account:" + banId : "account:unknown";
    }

    static void DetectConflicts(GmBatchDryRunReport report)
    {
        var seen = new Dictionary<string, List<GmBatchDryRunItemResult>>(StringComparer.OrdinalIgnoreCase);
        for (int i = 0; i < report.Items.Count; i++)
        {
            var cur = report.Items[i];
            if (!cur.Passed || string.IsNullOrEmpty(cur.ConflictKey)) { continue; }
            List<GmBatchDryRunItemResult> prior;
            if (!seen.TryGetValue(cur.ConflictKey, out prior)) { prior = new List<GmBatchDryRunItemResult>(); seen[cur.ConflictKey] = prior; }
            RecordPairConflicts(report, prior, cur);
            prior.Add(cur);
        }
        report.ConflictCount = report.Conflicts.Count;
    }
    static void RecordPairConflicts(GmBatchDryRunReport report, List<GmBatchDryRunItemResult> prior, GmBatchDryRunItemResult cur)
    {
        for (int i = 0; i < prior.Count; i++)
        {
            var prev = prior[i];
            bool mutual = IsMutuallyExclusive(prev.Action, cur.Action);
            if (!mutual && prev.Action != cur.Action) { continue; }
            string reason = mutual ? ("同目标互斥操作：" + prev.Action + " 与 " + cur.Action + " 作用于 " + cur.TargetScope)
                : ("同目标重复写操作：" + cur.Action + " 重复作用于 " + cur.TargetScope);
            report.Conflicts.Add(new GmBatchConflict
            {
                FirstSequence = prev.Sequence, SecondSequence = cur.Sequence, TargetScope = cur.TargetScope,
                ConflictType = mutual ? "MUTUAL_EXCLUSION" : "DUPLICATE_WRITE", Reason = reason
            });
            prev.HasConflict = true;
            cur.HasConflict = true;
        }
    }
    static bool IsMutuallyExclusive(string a, string b)
    {
        return (a == "ban" && b == "unban") || (a == "unban" && b == "ban")
            || (a == "backup" && b == "rollback") || (a == "rollback" && b == "backup")
            || (a == "send_mail" && b == "recall_mail") || (a == "recall_mail" && b == "send_mail");
    }
    static RollbackManifestEntry BuildRollbackEntry(int seq, string action, string scope, GmBatchBookmarkItem item)
    {
        var e = new RollbackManifestEntry { Sequence = seq, SourceAction = action, TargetScope = scope };
        switch (action)
        {
            case "send_mail": e.SuggestedRollbackAction = "recall_mail"; e.AutoReversible = true; e.Guidance = "未领取邮件可用 recall_mail 撤回，已领取需人工核对回收。"; break;
            case "recall_mail": e.SuggestedRollbackAction = "send_mail"; e.Guidance = "如需恢复已撤回邮件，请按原内容重新执行 send_mail。"; break;
            case "ban": e.SuggestedRollbackAction = "unban"; e.AutoReversible = true; e.Guidance = "执行 unban 并传入本次封禁记录 ID 即可解除封禁。"; break;
            case "unban": e.SuggestedRollbackAction = "ban"; e.AutoReversible = true; e.Guidance = "如需恢复停权，请按原封禁目标与剩余时长重新执行 ban。"; break;
            case "rates": e.SuggestedRollbackAction = "rates"; e.AutoReversible = true; e.Guidance = "提交前记录原倍率，回滚时对 " + GmCommandSchemaValidator.GetParam(item.Parameters, "key") + " 恢复变更前倍率。"; break;
            case "edit_character": e.SuggestedRollbackAction = "edit_character"; e.HighRisk = true; e.Guidance = "执行前记录变更前角色快照，回滚时按快照人工反向修正或用回滚令牌撤销。"; break;
            case "mute": e.SuggestedRollbackAction = "mute"; e.AutoReversible = true; e.Guidance = "对同一角色执行 mute(seconds=0) 即可解除禁言。"; break;
            case "rollback": e.SuggestedRollbackAction = "backup_first"; e.HighRisk = true; e.Guidance = "高危不可自动逆转：执行 rollback 前必须先执行 backup 生成保底快照。"; break;
            default: e.SuggestedRollbackAction = "none"; e.Guidance = "该操作为瞬时通知或只增快照，无需自动逆向指令。"; break;
        }
        return e;
    }
    static void FinalizeGate(GmBatchDryRunReport report)
    {
        if (report.TotalCount > 0 && report.ErrorCount == 0 && report.ConflictCount == 0 && report.ValidCount == report.TotalCount)
        { report.CanCommit = true; report.GateReason = "预演全绿，允许提交"; return; }
        report.CanCommit = false;
        if (report.ErrorCount > 0 && report.ConflictCount > 0) { report.GateReason = "存在 " + report.ErrorCount + " 条校验失败与 " + report.ConflictCount + " 组冲突，门禁阻断"; }
        else if (report.ErrorCount > 0) { report.GateReason = "存在 " + report.ErrorCount + " 条校验失败，门禁阻断"; }
        else { report.GateReason = "存在 " + report.ConflictCount + " 组同目标冲突，门禁阻断"; }
    }
    internal static void EnsureCanCommit(GmBatchDryRunReport report)
    {
        if (report == null) { throw new InvalidOperationException("缺少预演报告，提交门禁拒绝执行。"); }
        if (!report.CanCommit) { throw new InvalidOperationException("提交门禁阻断：" + report.GateReason); }
    }
    internal static int ExecuteWithGate(GmBatchDryRunReport report, Action<GmBatchDryRunItemResult> executor)
    {
        EnsureCanCommit(report);
        if (executor == null) { throw new ArgumentNullException("executor"); }
        int executed = 0;
        for (int i = 0; i < report.Items.Count; i++) { executor(report.Items[i]); executed++; }
        return executed;
    }
}
}
